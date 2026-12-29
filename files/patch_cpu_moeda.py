#!/usr/bin/env python3
# patch_cpu_moeda.py - Rig 1 (central_bot.py): mostra a moeda atual de cada rig de CPU no /cpu, /status e resumos.
# Le o campo numerico "mc" (1=XMR, 2=Tari, 3=Xelis) que o vigia das rigs de CPU passou a enviar na v44.
import shutil, py_compile, sys
P = "/home/user/central_bot.py"
A = '        l2 = "   \\u26cf %s" % cpu_fm(tot)\n'
B = ('        _mc = {1: "XMR", 2: "Tari", 3: "Xelis"}.get(int(st.get("mc") or 0), "")\n'
     '        l2 = "   \\u26cf %s%s" % ((_mc + " \\u00b7 ") if _mc else "", cpu_fm(tot))\n')
s = open(P).read()
if s.count(A) != 1:
    print("trecho nao encontrado uma vez so"); sys.exit(1)
shutil.copy2(P, P + ".bak_mc")
open(P, "w").write(s.replace(A, B))
try:
    py_compile.compile(P, doraise=True)
except Exception as e:
    shutil.copy2(P + ".bak_mc", P); print("nao compila, desfeito", type(e).__name__); sys.exit(1)
print("OK")
