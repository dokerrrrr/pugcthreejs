"""Count actual in-process SDK messages separately from alternative exposures to a model."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import tiktoken

LAB = Path(__file__).resolve().parents[1]
WORK = LAB.parent/'work/mcp'


def compact(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def restore(folder):
    """Reconstruct the measured strings from the recorded exchanges without using the SDK."""
    wire=[json.loads(line) for line in (folder/'wire.jsonl').read_text().splitlines()]
    meta=json.loads((folder/'meta.json').read_text())
    assert json.loads(wire[1]['raw'])['result']['protocolVersion']==meta['protocol']
    assert json.loads(wire[4]['raw'])['result']['tools']==[json.loads(meta['tool'])]
    replies={json.loads(v['raw'])['id']:v['raw'] for v in wire if v['label']=='server'}
    observed=[]
    for event in wire:
        if event['label']!='client':
            continue
        request=event['raw']
        obj=json.loads(request)
        if obj['method']=='tools/call':
            response=replies[obj['id']]
            result=json.loads(response)['result']
            body=result['content']
            assert json.loads(body[0]['text'])==result['structuredContent']
            # Preserve JS numbers and the literal serialized result, including key order.
            assert response.startswith('{"result":')
            payload=response[len('{"result":'):].rsplit(',"jsonrpc":',1)[0]
            args=obj['params']['arguments']
            item=dict(key=args['capture'],mode=args['mode'],request=request,response=response,
                      text=body[0]['text'],structured=body[0]['text'],result=payload,
                      arguments=compact(obj['params']))
            if args['mode']=='full':
                name='initial-failure' if args['capture']=='before' else 'verification'
                item['original']=(LAB/'media/tide'/(name+'.json')).read_text()
                assert json.loads(item['original'])==result['structuredContent']
            else:
                item['link']=compact(body[1])
            observed.append(item)
        elif obj['method']=='resources/read':
            response=replies[obj['id']]
            data=json.loads(response)
            if 'error' in data:
                assert data['error']['code']==-32602
                continue
            link=json.loads(observed[-1]['link'])
            assert link['uri']==obj['params']['uri']==data['result']['contents'][0]['uri']
            observed[-1]['fetch']=dict(request=request,response=response,arguments=compact(obj['params']),
                                       text=data['result']['contents'][0]['text'])
    return dict(meta=meta,wire=wire,observed=observed)


def measure(capture):
    meta = dict(capture['meta'])
    tool = meta.pop('tool')
    wire = capture['wire']
    assert len(wire)==19
    requests = {}
    for event in wire:
        msg = json.loads(event['raw'])
        if event['label']=='client' and 'id' in msg:
            requests[msg['id']] = msg['method']
    assert list(requests.values()).count('tools/call')==4
    assert list(requests.values()).count('resources/read')==3
    result = dict(meta=meta,tool=json.loads(tool),wire_messages=len(wire),
        transcript_sha256=sha256(json.dumps(wire,ensure_ascii=False,separators=(',',':')).encode()).hexdigest(),
        evidence={},encodings={})
    assert [(i['key'],i['mode']) for i in capture['observed']] == [
        (k,m) for k in ('before','after') for m in ('full','brief')]
    for suffix in ('o200k_base','cl100k_base'):
        enc=tiktoken.get_encoding(suffix)
        def count(data):
            return len(enc.encode_ordinary(data))
        records={}
        for r in capture['observed']:
            name=r['key']+'_'+r['mode']
            via_wire = json.loads(r['response'])['result']
            assert json.loads(r['structured'])==json.loads(r['text'])==via_wire['structuredContent']
            assert via_wire==json.loads(r['result'])
            stats={k:count(v) for k,v in r.items() if k not in ('fetch','key','mode')}
            stats['request_bytes']=len(r['request'].encode())
            stats['response_bytes']=len(r['response'].encode())
            stats['single']=stats['text']+stats.get('link',0)
            stats['duplicated']=stats['single']+stats['structured']
            if 'fetch' in r:
                read=r['fetch']
                link=json.loads(r['link'])
                blob=(LAB/'media/tide'/link['name']).read_bytes()
                assert blob==read['text'].encode() and link['uri'].endswith(sha256(blob).hexdigest())
                result['evidence'][r['key']]=dict(link=link,brief=json.loads(r['text']))
                stats['read']={k:count(v) for k,v in read.items()}
                stats['read_bytes']=len(read['response'].encode())
            records[name]=stats
        full=[records[k+'_full'] for k in ('before','after')]
        brief=[records[k+'_brief'] for k in ('before','after')]
        scenarios={}
        for key,two,field,fetch in [
            ('full',full,'single',0),('both_fields',full,'duplicated',0),
            ('whole_result',full,'result',0),('brief',brief,'single',0),
            ('brief_both',brief,'duplicated',0),('open_first',brief,'single',1),
            ('open_both',brief,'single',2)]:
            incoming=count(tool)+sum(x[field] for x in two)+sum(x['read']['text'] for x in two[:fetch])
            actions=sum(x['arguments'] for x in two)+sum(x['read']['arguments'] for x in two[:fetch])
            scenarios[key]=dict(input=incoming,output=actions,total=incoming+actions,calls=2+fetch)
        result['encodings'][suffix]=dict(tool=count(tool),observations=records,scenarios=scenarios)
    return result


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',action='store_true',help='Use the archived JSON-RPC trace without Node.js')
    args=p.parse_args()
    WORK.mkdir(parents=True,exist_ok=True)
    if args.archive:
        capture=restore(LAB/'results/mcp')
    else:
        original=json.loads((WORK/'transcript.json').read_text())
        (WORK/'meta.json').write_text(compact(original['meta'])+'\n')
        (WORK/'wire.jsonl').write_text(''.join(compact(v)+'\n' for v in original['wire']))
        capture=restore(WORK)
        assert capture==original
    report=measure(capture)
    (WORK/'cost.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    for enc,v in report['encodings'].items():
        print(enc,v['tool'],v['scenarios'])
