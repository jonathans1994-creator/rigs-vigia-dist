#!/usr/bin/env python3
# patch_calib_alerta.py - Rig 1: o calibrador do KRX avisa com destaque quando o fator muda mais de 30% de um dia pro outro.
import os, shutil, py_compile, sys
P = os.environ.get("PK", "/home/user/pool_krx.py")
A = ('    return "Calibrador KRX: fator %.2f \\u2192 %.2f (hoje medi %.2f; m\\u00e9dia dos \\u00faltimos %d dias)" % (antes, fator, novo, len(hist))\n')
B = ('    _av = "\\u26a0\\ufe0f " if antes and abs(fator / antes - 1) > 0.30 else ""\n'
     '    return _av + "Calibrador KRX: fator %.2f \\u2192 %.2f (hoje medi %.2f; m\\u00e9dia dos \\u00faltimos %d dias)" % (antes, fator, novo, len(hist)) + (" \\u2014 mudou mais de 30%%, vou acompanhar" if _av else "")\n')
s = open(P).read()
if s.count(A) != 1:
    print("trecho nao achado 1x"); sys.exit(1)
shutil.copy2(P, P + ".bak_alerta")
open(P, "w").write(s.replace(A, B))
try:
    py_compile.compile(P, doraise=True)
except Exception as e:
    shutil.copy2(P + ".bak_alerta", P); print("nao compila, desfeito", type(e).__name__); sys.exit(1)
print("OK")
