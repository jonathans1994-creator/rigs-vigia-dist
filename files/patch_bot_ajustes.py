#!/usr/bin/env python3
# patch_bot_ajustes.py - Rig 1: (1) /cpu da Bancada: moeda vale para o 2o valor (CPU), nao para a GPU;
# (2) /saude enxuto: so o veredito (o que precisa de atencao), sem repetir o /status.
# Troca por texto exato, com backup, py_compile e volta atras se algo falhar.
import os, shutil, py_compile, sys
H = os.environ.get("BOT_DIR", "/home/user/")
CB, SR = H + "central_bot.py", H + "saude_rigs.py"
CB_T = [
 ('        l2 = "   \\u26cf %s%s" % ((_mc + " \\u00b7 ") if _mc else "", cpu_fm(tot))\n',
  '        _t2 = st.get("tot2")\n'
  '        l2 = "   \\u26cf %s%s" % ((_mc + " \\u00b7 ") if (_mc and not _t2) else "", cpu_fm(tot))\n'),
 ('        l2 += " \\u00b7 2\\u00ba: %s" % cpu_fm(st["tot2"])\n',
  '        l2 += " \\u00b7 %s: %s" % ((_mc or "2\\u00ba"), cpu_fm(st["tot2"]))\n'),
]
SR_T = [
 ('    return "\\U0001F4CA <b>%s</b>\\n\\n%s\\n\\n%s" % (titulo, ctx["status"](), veredito(ctx, agora, est))\n',
  '    return "\\U0001F4CA <b>%s</b>\\n\\n%s" % (titulo, veredito(ctx, agora, est))\n'),
]
def aplicar(path, trocas):
    s = open(path).read()
    for a, b in trocas:
        if s.count(a) != 1:
            print("trecho nao achado 1x em", os.path.basename(path), a[:50].strip()); return False
        s = s.replace(a, b)
    shutil.copy2(path, path + ".bak_ajb")
    open(path, "w").write(s)
    try:
        py_compile.compile(path, doraise=True)
    except Exception as e:
        shutil.copy2(path + ".bak_ajb", path); print("nao compila, desfeito", os.path.basename(path), type(e).__name__); return False
    return True
if __name__ == "__main__":
    a = aplicar(CB, CB_T)
    b = aplicar(SR, SR_T)
    print("OK" if a and b else "PARCIAL/FALHOU: central=%s saude=%s" % (a, b))
    sys.exit(0 if a and b else 1)
