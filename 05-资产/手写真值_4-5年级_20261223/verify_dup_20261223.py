import json,time,re,requests
BASE="http://demo.example.com"
tok=requests.post(f"{BASE}/api/auth/login",json={"username":"test01","password":"<TEST_PASSWORD>"},timeout=30).json()["accessToken"]
out=[]
for n in (53,65,146):
    name=f"image{n}.jpeg"
    t0=time.perf_counter()
    with open(f"rot/{name}","rb") as fh:
        r=requests.post(f"{BASE}/api/attachments/upload",headers={"Authorization":f"Bearer {tok}"},
                        files={"file":(name,fh,"image/jpeg")},timeout=600)
    dt=round((time.perf_counter()-t0)*1000)
    b=r.json() if r.status_code==200 else {}
    t=b.get("extractedText","") or ""
    out.append({"图":name,"HTTP":r.status_code,"耗时ms":dt,"文本长度":len(t),"engine":(b.get("meta") or {}).get("engine",""),"文本":t})
    print(n,r.status_code,dt,len(t),flush=True)
    json.dump(out,open("verify_dup_20261223.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE")
