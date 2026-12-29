#!/usr/bin/env python3
"""Patch do switcher_krx_prl.py: garantir_minerador espera ate ~5 min, le o log
do minerador antes de agir e da no maximo UM 'miner start'. Uso: patch_espera_miner.py ARQUIVO"""
import sys, shutil, py_compile, os
arq = sys.argv[1]
src = open(arq, encoding="utf-8").read()
ini = src.find("def garantir_minerador(nome):")
fim = src.find("def hive_cmd(cmd):")
if src.count("def garantir_minerador(nome):") != 1 or fim < ini or ini < 0:
    sys.exit("marcadores nao encontrados; nada mudado")
if "ESPERA_MINER" in src:
    sys.exit("ja aplicado; nada mudado")
bloco = src[ini:fim]
if "miner start" not in bloco or "pgrep" not in bloco:
    sys.exit("bloco inesperado; nada mudado")
novo = '''ESPERA_MINER = 300  # segundos esperando o processo subir antes de qualquer miner start

def _log_miner(nome, n=8):
    """Ultimas linhas do log do minerador, sem tokens, para ficar no log do switcher."""
    import glob, re
    d = {"PRL": "fl4shminer", "KRX": "fckhash"}[nome]
    arqs = sorted(glob.glob("/var/log/miner/%s/*.log" % d), key=os.path.getmtime)
    if not arqs:
        return ["(sem log de %s)" % d]
    with open(arqs[-1], errors="replace") as f:
        ls = f.read().splitlines()[-n:]
    out = []
    for l in ls:
        if re.search(r"token|pass|wallet|bot[0-9]{6,}", l, re.I):
            continue
        out.append(re.sub(r"[A-Za-z0-9_:.-]{28,}", "<x>", l)[:160])
    return out

def garantir_minerador(nome):
    proc = {"PRL": "fl4shminer", "KRX": "fckhash|keryx-miner-supr"}[nome]

    def subiu(seg):
        for _ in range(max(1, seg // 5)):
            time.sleep(5)
            if subprocess.run(["pgrep", "-f", proc], capture_output=True).returncode == 0:
                return True
        return False

    if subiu(ESPERA_MINER):
        return
    logging.warning("Minerador %s nao subiu em %d s; leio o log antes de agir", nome, ESPERA_MINER)
    try:
        for l in _log_miner(nome):
            logging.warning("log %s: %s", nome, l)
    except Exception as e:
        logging.warning("nao consegui ler o log de %s: %s", nome, e)
    logging.warning("Minerador %s: miner start (unico)", nome)
    hive_cmd("miner start")
    if subiu(ESPERA_MINER):
        return
    raise RuntimeError("Minerador %s nao subiu" % nome)

'''
shutil.copy2(arq, arq + ".bak_espera")
open(arq, "w", encoding="utf-8").write(src[:ini] + novo + src[fim:])
py_compile.compile(arq, doraise=True)
print("ok: aplicado (backup %s.bak_espera)" % arq)
