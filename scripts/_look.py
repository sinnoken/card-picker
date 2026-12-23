import json,re,pathlib
for d in sorted(pathlib.Path("pages").iterdir()):
    seen=set(); print("=====",d.name)
    for m in json.load(open(d/"index.json")):
        t=(d/f"{m['n']}.txt").read_text()
        hits={k:len(re.findall(k,t)) for k in("不回饋","不適用","一般消費","手續費","1.5%","2027|116[/年]")}
        print(f"--P{m['n']} {m['chars']} {hits}")
        for u,l in m["links"].items():
            if u not in seen and re.search("一般消費|不回饋|手續費|約定|回饋|公告|權益|活動詳情",l): seen.add(u); print("  L",l[:40],"->",u[:170])
