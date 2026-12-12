"""Predeclared micro-tasks. Same prompts and geometry across surface syntaxes."""
SYSTEM = ("Return ONLY valid source for this interface, no prose or Markdown. "
          "Coordinates are integer game cm, Z up. A post is object 12088, a bench 16052. "
          "Each new placement needs a different string id of your choice. "
          "Defaults: yaw 0 degrees, scales 1. Coordinates are absolute. "
          "Use no other fields or operations.\n")

CARDS = {
    'B': """Return a JSON array of native compose operations. Example adding a post, updating an existing bench, and adding three posts in a row:
[{"op":"add","id":"a","fields":{"objectId":12088,"at_cm":[100,200,300],"yaw_deg":45}},{"op":"update","id":"b","fields":{"at_cm":[120,200,300]}},{"op":"array","id":"p","fields":{"objectId":12088,"at_cm":[200,200,300]},"axes":[{"count":3,"step_cm":[100,0,0]}]}]
Scale in fields is optional "scale":[1,1,2]. Only operations needed for this task.""",
    'P': """Return Python statements. a(id,oid,x,y,z,yaw=0,sx=1,sy=1,sz=1) adds, u(id,x,y,z) updates. Use positional arguments. Allowed: numbers, strings, f-strings, simple arithmetic, for i in range(N). Example adding a post, updating an existing bench, and adding three posts in a row:
a('a',12088,100,200,300,45)
u('b',120,200,300)
for i in range(3):
    a(f'p{i}',12088,200+100*i,200,300)
Only statements needed for this task.""",
    'D': """Return lines with space-separated fields. Add: id oid x y z [yaw [sx sy sz]]. Update: =id x y z. Optional prefix N| repeats a line with i from 0 to N-1. Inside id use {i}. Use numeric arithmetic without spaces. Example adding a post, updating an existing bench, and adding three posts in a row:
a 12088 100 200 300 45
=b 120 200 300
3|p{i} 12088 200+100*i 200 300
Only lines needed for this task.""",
    'Q': """Return SQLite statements on p(id,oid,x,y,z,yaw,sx,sy,sz). seq(i) has integers from 0 to 99. Example adding a post, updating an existing bench, and adding three posts in a row:
INSERT INTO p(id,oid,x,y,z,yaw) VALUES('a',12088,100,200,300,45);
UPDATE p SET x=120,y=200,z=300 WHERE id='b';
INSERT INTO p(id,oid,x,y,z) SELECT 'p'||i,12088,200+100*i,200,300 FROM seq WHERE i<3;
Only statements needed for this task.""",
}
TASKS = [
    "Поставь одну скамью в (49100,50100,1065) с поворотом 90 градусов.",
    "Поставь семь стоек вдоль +Y. Первая (49000,50000,1065), шаг 180 см.",
    "Поставь стойки в четырёх углах прямоугольника с центром (49000,51000,1065), шириной 600 по X и глубиной 400 по Y.",
    "Поставь пять стоек вдоль +X от (49000,51000,1065) с шагом 250. Их вертикальные масштабы по порядку 1, 1.2, 1.4, 1.6, 1.8. Остальные масштабы 1.",
    "Есть стойки a=(49000,50000,1065), b=(49100,50000,1065), c=(49200,50100,1065). Только c верни на линию остальных, оставь её X и Z.",
    "Есть скамьи l=(48800,50900,1065), r=(49200,50900,1065) и стойка m=(49000,51200,1065). Раздвинь скамьи вдоль X симметрично до расстояния 700 см. Стойку оставь без изменений."
]
SEEDS = [17, 43, 89]
SETTINGS = dict(temperature=0.35, top_p=0.9, top_k=40, max_tokens=320, repeat_penalty=1.0)
MODELS = {
    'coder15': ('Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF','f86cb2c1fa58255f8052cc32aeede1b7482d4361',
                'qwen2.5-coder-1.5b-instruct-q4_k_m.gguf','cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046'),
    'qwen4': ('unsloth/Qwen3-4B-Instruct-2507-GGUF','a06e946bb6b655725eafa393f4a9745d460374c9','Qwen3-4B-Instruct-2507-Q4_K_M.gguf','3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597')
}


def fixtures(t):
    def row(name,x,y,oid=12088,yaw=0,sz=1):
        return (name,oid,x,y,1065,yaw,1,1,sz)
    if t == 0:
        return [], [row('b',49100,50100,16052,90)]
    if t == 1:
        return [], [row(str(i),49000,50000+180*i) for i in range(7)]
    if t == 2:
        return [], [row(f'{x}-{y}',x,y) for x in (48700,49300) for y in (50800,51200)]
    if t == 3:
        return [], [row(str(i),49000+250*i,51000,sz=(5+i)/5) for i in range(5)]
    if t == 4:
        others = [row('a',49000,50000),row('b',49100,50000)]
        return others+[row('c',49200,50100)], others+[row('c',49200,50000)]
    mid = row('m',49000,51200)
    def benches(d):
        return [row('l',49000-d,50900,16052),row('r',49000+d,50900,16052),mid]
    return benches(200), benches(350)
