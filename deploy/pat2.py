import shutil, py_compile
P = "/home/user/central_bot.py"
s = open(P, encoding="utf-8").read()
assert "hist=HIST" not in s
shutil.copy(P, P + ".bak_saude2")
a = "status=status_todas, tg=tg)"
assert s.count(a) == 1
s = s.replace(a, "status=status_todas, tg=tg, hist=HIST, tz=TZ)")
b = '    elif c == "/saude":'
assert s.count(b) == 1
s = s.replace(b, '    elif c == "/tempo": tg(saude.tempo_texto(_saude_ctx(), 3), chat)\n' + b)
s = s.replace("/saude \\u00b7 situa", "/tempo \\u00b7 horas por moeda de cada rig (3 dias)\\n\\U0001FA7A /saude \\u00b7 situa", 1)
open(P, "w", encoding="utf-8").write(s)
py_compile.compile(P, doraise=True)
print("patch2 ok")
