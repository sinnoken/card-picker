import json,re,pathlib
for d in sorted(pathlib.Path("pages").iterdir()):
    for m in json.load(open(d/"index.json")):
        t=(d/f"{m['n']}.txt").read_text()
        if m["chars"]<450: print("SHORT",d.name,m["n"],repr(t[:200]))
        for k in ("國外交易手續費","國外交易服務費","一般消費不包含","不包含","1.5%"):
            i=t.find(k)
            if i>=0 and m["type"] in("fee","exclusions"): print("HIT",d.name,m["n"],k,"|",t[max(0,i-60):i+120].replace("\n"," "))
