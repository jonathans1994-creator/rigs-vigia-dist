#!/usr/bin/env python3
"""Restaura a funcao comando() do switcher da Rig 2 (apagada sem querer pelo patch de ajuda 26/12 22:13).
Le o bloco do backup bak_gr na propria rig e insere antes de 'def esperar('. Aborta se algo nao bater."""
import sys, shutil, py_compile, re
D = "/home/user/"
ALVO = D + "switcher_krx_prl.py"
BAK = D + "switcher_krx_prl.py.bak_gr"
atual = open(ALVO, encoding="utf-8").read()
if re.search(r"^def comando\(cmd, estado\):", atual, re.M):
    print("ja existe comando()"); sys.exit(0)
bak = open(BAK, encoding="utf-8").read().split("\n")
ini = [i for i, l in enumerate(bak) if l.startswith("def comando(cmd, estado):")]
if len(ini) != 1:
    print("ABORTA: bloco nao unico no backup", len(ini)); sys.exit(2)
fim = ini[0] + 1
while fim < len(bak) and (bak[fim] == "" or bak[fim][0] in " \t"):
    fim += 1
bloco = "\n".join(bak[ini[0]:fim]).rstrip("\n") + "\n\n\n"
for nome in ("NOMES", "texto_valor", "trocar", "telegram", "_apelido", "_texto_ajuda"):
    if not re.search(r"^(def )?%s\b" % nome, atual, re.M) and nome not in atual:
        print("ABORTA: falta", nome); sys.exit(3)
if atual.count("\ndef esperar(") != 1:
    print("ABORTA: ancora esperar"); sys.exit(4)
shutil.copy(ALVO, ALVO + ".bak_cmd")
open(ALVO, "w", encoding="utf-8").write(atual.replace("\ndef esperar(", "\n" + bloco + "def esperar(", 1))
try:
    py_compile.compile(ALVO, doraise=True)
except Exception as e:
    shutil.copy(ALVO + ".bak_cmd", ALVO); print("ERRO compilar, revertido:", e); sys.exit(5)
print("OK comando() restaurado,", fim - ini[0], "linhas")
