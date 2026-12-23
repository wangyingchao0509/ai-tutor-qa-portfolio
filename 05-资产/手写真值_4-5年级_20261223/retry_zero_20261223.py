import json,re,time,requests,os
BASE="http://demo.example.com"
OUT='sys_results_20261223.json'
d=json.load(open(OUT,encoding='utf-8'))
tok=requests.post(f"{BASE}/api/auth/login",json={"username":"test01","password":"<TEST_PASSWORD>"},timeout=30).json()["accessToken"]
def analyze(t):
    return {"图块":len(re.findall(r'\[图\]',t))+len(re.findall(r'\[图[：:]',t)),
            "表格":t.count('<table>'),
            "算式":len(re.findall(r'\d+\s*[×÷+\-]\s*\d+\s*=\s*\d*',t)),
            "作答标记":len(re.findall(r'答[:：]|所以|因此|解[:：]',t))}
todo=[i for i,r in enumerate(d) if r.get('文本长度',0)==0]
print('retry',len(todo),flush=True)
for k,idx in enumerate(todo,1):
    r=d[idx]; n=int(re.search(r'\d+',r['图']).group()); name=f'image{n}.jpeg'
    res=None
    for att in (1,2):
        t0=time.perf_counter()
        try:
            with open(f'rot/{name}','rb') as fh:
                u=requests.post(f"{BASE}/api/attachments/upload",headers={"Authorization":f"Bearer {tok}"},
                                files={"file":(name,fh,"image/jpeg")},timeout=600)
            dt=round((time.perf_counter()-t0)*1000)
            b=u.json() if u.status_code==200 else {}
        except Exception as e:
            dt=round((time.perf_counter()-t0)*1000); u=type('X',(),{'status_code':0})(); b={'_err':str(e)[:120]}
        text=b.get('extractedText','') or ''; meta=b.get('meta') or {}
        res={"图":r['图'],"HTTP":u.status_code,"耗时ms":dt,"文本长度":len(text),
             "blocks":(meta.get('layout') or {}).get('blocks'),**analyze(text),
             "id":b.get('id',''),"engine":meta.get('engine',''),"文本":text}
        if text: break
    d[idx]=res
    print(f"[{k}/{len(todo)}] {name} try{att} HTTP={res['HTTP']} {res['耗时ms']}ms 字数={res['文本长度']} engine={res['engine']}",flush=True)
    json.dump(d,open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
