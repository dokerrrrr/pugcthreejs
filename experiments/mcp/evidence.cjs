// Read-only laboratory transport. No listening socket, game writes, model or external service.
const {strict: assert} = require('node:assert');
const {createHash} = require('node:crypto');
const {readFileSync,writeFileSync} = require('node:fs');
const {createRequire} = require('node:module');
const {resolve} = require('node:path');
const work = resolve(__dirname, '../../work/mcp');
const load = createRequire(resolve(work,'package.json'));
const {Server} = load('@modelcontextprotocol/sdk/server/index.js');
const {Client} = load('@modelcontextprotocol/sdk/client/index.js');
const {InMemoryTransport} = load('@modelcontextprotocol/sdk/inMemory.js');
const {ListToolsRequestSchema,CallToolRequestSchema,ReadResourceRequestSchema,
       McpError,ErrorCode} = load('@modelcontextprotocol/sdk/types.js');
const digest = text => createHash('sha256').update(text).digest('hex');
const fixtures = new Map();
for (const [key,file] of [['before','initial-failure.json'],['after','verification.json']]) {
    const text = readFileSync(resolve(__dirname,'../media/tide',file),'utf8');
    const raw = JSON.parse(text);
    const record = raw.data ?? raw;
    const sha = record.pugc_sha256 ?? record.sha;
    assert.match(sha,/^[0-9a-f]{64}$/);
    const uri = 'pugc-evidence://report/' + digest(text);
    fixtures.set(key,{key,file,text,raw,sha,uri});
}

function brief(raw) {
    const record = raw.data ?? raw;
    const sha = record.pugc_sha256 ?? record.sha;
    const checks = record.checks.map(c=>{
        const problems=c.obstacles ?? c.issues;
        const p=problems[0]?.obstacle ?? problems[0];
        const sample=p ? {id:p.instance_id,oid:p.object_id,index:p.source_ref.record_index} : undefined;
        if (sample) assert.equal(p.source_ref.pugc_sha256,sha);
        return {id:c.id,status:c.status,coverage:c.coverage,problems:problems.length,
                missing:c.missing_geometry.length,samples:c.samples?.length,sample};
    });
    const failed=raw.status==='error' || record.valid===false ||
        checks.some(c=>c.status==='fail'||c.problems>0);
    const complete=checks.length===2 && checks.every(c=>c.status==='pass' &&
        c.coverage==='complete' && c.missing===0);
    return {pugc_sha256:sha, outcome:failed?'fail':complete?'pass':'unknown',
            client_collision:'unknown', checks};
}

const tool = {
    name:'report',description:'Чтение сохранённой проверки статической геометрии. Отказ проверки остаётся в данных.',
    inputSchema:{type:'object',required:['capture','mode'],additionalProperties:false,
        properties:{capture:{type:'string',enum:['before','after']},mode:{type:'string',enum:['full','brief']}}},
    outputSchema:{type:'object',additionalProperties:true},annotations:{readOnlyHint:true}
};

async function main() {
    const server=new Server({name:'pugc-lab',version:'1.0.0'},{capabilities:{tools:{},resources:{}}});
    server.setRequestHandler(ListToolsRequestSchema,async()=>({tools:[tool]}));
    server.setRequestHandler(CallToolRequestSchema,async ({params})=>{
        const {capture,mode} = params.arguments;
        if (params.name!=='report'||!fixtures.has(capture)||!['full','brief'].includes(mode)) {
            throw new McpError(ErrorCode.InvalidParams,'Unknown capture or mode');
        }
        const {raw,file,uri}=fixtures.get(capture);
        const data=mode==='full'?raw:brief(raw);
        const content=[{type:'text',text:JSON.stringify(data)}];
        if (mode==='brief') content.push({type:'resource_link',name:file,uri,mimeType:'application/json'});
        return {content,structuredContent:data,isError:false};
    });
    server.setRequestHandler(ReadResourceRequestSchema,async ({params:{uri}})=>{
        const fixture=[...fixtures.values()].find(v=>v.uri===uri);
        if (!fixture) throw new McpError(ErrorCode.InvalidParams,'Unknown report');
        return {contents:[{uri,text:fixture.text,mimeType:'application/json'}]};
    });
    const client=new Client({name:'accounting',version:'1.0.0'});
    const [ct,st]=InMemoryTransport.createLinkedPair();
    const wire=[];
    for (const [label,transport] of [['client',ct],['server',st]]) {
        const send=transport.send.bind(transport);
        transport.send=async(msg,opt)=>{
            const raw=JSON.stringify(msg);
            wire.push({label,raw});
            return send(JSON.parse(raw),opt);
        };
    }
    await server.connect(st);
    await client.connect(ct);
    const protocol=JSON.parse(wire[1].raw).result.protocolVersion;
    const catalog=await client.listTools();
    assert.equal(catalog.tools.length,1);
    const observed=[];
    for (const [key,fixture] of fixtures) {
        for (const mode of ['full','brief']) {
            const args={name:'report',arguments:{capture:key,mode}};
            const result=await client.callTool(args);
            assert.equal(result.isError,false);
            const data=result.structuredContent;
            assert.deepEqual(data,JSON.parse(result.content[0].text));
            const item={key,mode,request:wire.at(-2).raw,response:wire.at(-1).raw,
                        text:result.content[0].text,structured:JSON.stringify(data),
                        result:JSON.stringify(result),arguments:JSON.stringify(args)};
            if (mode==='full') {
                assert.deepEqual(data,fixture.raw);
                item.original=fixture.text;
            } else {
                assert.equal(data.pugc_sha256,fixture.sha);
                assert.equal(data.outcome,key==='before'?'fail':'pass');
                assert.deepEqual(data.checks.map(x=>x.problems),key==='before'?[10,30]:[0,0]);
                const link=result.content[1];
                assert.equal(link.type,'resource_link');
                const reply=await client.readResource({uri:link.uri});
                const text=reply.contents[0].text;
                assert.equal(link.uri,'pugc-evidence://report/'+digest(text));
                assert.equal(fixture.text,text);
                item.link=JSON.stringify(link);
                item.fetch={request:wire.at(-2).raw,response:wire.at(-1).raw,
                            arguments:JSON.stringify({uri:link.uri}),text};
            }
            observed.push(item);
        }
    }
    const incomplete=structuredClone(fixtures.get('after').raw);
    incomplete.checks[1].coverage='partial';
    assert.equal(brief(incomplete).outcome,'unknown');
    await assert.rejects(client.readResource({uri:'pugc-evidence://report/'+'0'.repeat(64)}),
                         e=>e.code===ErrorCode.InvalidParams);
    const meta={node:process.version,sdk:load('./node_modules/@modelcontextprotocol/sdk/package.json').version,
                protocol,tool:JSON.stringify(catalog.tools[0]),incomplete:'unknown',unknown_uri:'rejected'};
    writeFileSync(resolve(work,'transcript.json'),JSON.stringify({meta,observed,wire}));
    console.log(meta,wire.length,'messages including handshake and a negative control');
    await client.close();
    await server.close();
}

main().catch(e=>{console.error(e);process.exitCode=1;});
