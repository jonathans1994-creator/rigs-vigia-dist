#!/usr/bin/env python3
# Gera e ASSINA manifest.json (SHA-256 de cada arquivo + ed25519). Uso: build_manifest.py N (N sempre maior que o anterior).
import hashlib, json, sys, time
def h(p): return hashlib.sha256(open("files/" + p, "rb").read()).hexdigest()
H = "/home/user/"
DG = {"src": "files/rig_diag.py", "dst": H + "rig_diag.py"}
UPD = {"src": "files/rigs_update.py", "dst": H + "rigs_update.py"}
BK = {"src": "files/backup_config.py", "dst": H + "backup_config.py"}
DGL = [DG] if "--com-diag" in sys.argv else []
VV = {"src": "files/vigia_versoes.py", "dst": H + "vigia_versoes.py"}
FG = {"src": "files/feed_gate.py", "dst": H + "feed_gate.py"}
VVL = [VV, FG] if "--com-vigia" in sys.argv else []
HM = {"src": "files/hive_mirror.py", "dst": H + "hive_mirror.py"}
VVL = VVL + ([HM] if "--com-mirror" in sys.argv else [])
roles = {
  "cpu":     [{"src": "files/vigia_cpu_xmrig.py", "dst": H + "vigia_cpu.py", "restart": "vigia-cpu"}, UPD, BK] + DGL + VVL,
  "bancada": [{"src": "files/vigia_cpu_bancada.py", "dst": H + "vigia_cpu.py", "restart": "vigia-cpu"}, UPD, BK] + DGL + VVL,
  "main":    [{"src": "files/vigia_extra.py", "dst": H + "vigia_extra.py", "restart": "vigia-extra"}, UPD, BK] + DGL + VVL,
}
if "--com-exaustor" in sys.argv:
    roles["main"].append({"src": "files/exaustor.py", "dst": H + "exaustor.py"})
if "--com-prl" in sys.argv:
    roles["main"].append({"src": "files/prl_registro.py", "dst": H + "prl_registro.py"})
if "--com-trocador" in sys.argv:
    for rr in ("cpu", "bancada", "main"):
        roles[rr].append({"src": "files/cpu_switcher.py", "dst": H + "cpu_switcher.py"})
import os
DS = "diag_seq.txt"
dseq = int(open(DS).read().strip()) if os.path.exists(DS) else 0
if "--diag" in sys.argv:
    dseq += 1; open(DS, "w").write(str(dseq))
_args = list(sys.argv)
sys.argv = [a for a in sys.argv if not a.startswith("--")]
for r in roles.values():
    for a in r: a["sha256"] = h(a["src"].split("/", 1)[1])
import subprocess, glob, datetime
# v50: patches assinados (dados): rigs/patches/*.json; rigs, expira e descricao vem do proprio JSON e ficam no manifesto ASSINADO
patches = []
for pf in sorted(glob.glob("rigs/patches/*.json")):
    sp = json.load(open(pf)); raw = open(pf, "rb").read()
    exp = datetime.datetime.strptime(sp["expira"], "%Y-%m-%d").replace(hour=23, minute=59, tzinfo=datetime.timezone.utc).timestamp()
    patches.append({"id": sp["id"], "src": pf, "sha256": hashlib.sha256(raw).hexdigest(), "rigs": sp["rigs"], "expira": exp, "descricao": sp.get("descricao", "")})
seq = int(sys.argv[1]); v = "v%d" % seq
json.dump(dict({"versao": v, "seq": seq, "diag_seq": dseq, "roles": roles, "patches": patches}, **({"teste_moeda": json.load(open("teste_moeda.json"))} if os.path.exists("teste_moeda.json") else {}), **({"oc_set": json.load(open("oc_set.json"))} if os.path.exists("oc_set.json") else {}), **({"guarda_reload": json.load(open("guarda_reload.json"))} if os.path.exists("guarda_reload.json") else {}), **({"guarda_aprovar": json.load(open("guarda_aprovar.json"))} if os.path.exists("guarda_aprovar.json") else {}), **({"diag_modo": "completo"} if "--completo" in _args else {})) , open("manifest.json", "w"), indent=1)
subprocess.check_call(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", "/home/claude/.signing/priv.pem", "-in", "manifest.json", "-out", "manifest.sig"])
print("manifest", v, "assinado")
