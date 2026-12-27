#!/usr/bin/env python3
# Vigia extra (so avisa, nao mexe em nada): minerador reiniciando em loop
# (v3: teste de atualizacao de ponta a ponta; sem mudanca de comportamento)
# e minerador sem nenhum share aceito por muito tempo.
import json, os, sys, time
sys.path.insert(0, "/home/user")
STAT = os.environ.get("VE_STAT", "/run/hive/last_stat.json")
LOOP_N, LOOP_JAN, LOOP_REAL = 4, 3600, 6 * 3600
SEM_SHARE, SEM_REAL = 2700, 6 * 3600

def enviar(msg):
    try:
        import notifica
        notifica.enviar(msg)
    except Exception as e:
        print("sem envio:", e, msg)

def ler():
    try:
        if time.time() - os.path.getmtime(STAT) > 300:
            return None
        d = json.load(open(STAT))
        m = (d.get("params", d) or {}).get("miner_stats") or {}
        ar = m.get("ar") or [0, 0]
        hs = m.get("hs") or []
        tot = sum(float(x) for x in hs if isinstance(x, (int, float))) if isinstance(hs, list) else float(hs or 0)
        return int(m.get("uptime") or 0), int(ar[0] or 0), tot, str(m.get("algo") or "?")
    except Exception:
        return None

class Vigia:
    def __init__(self):
        self.up = None; self.reinicios = []; self.av_loop = 0
        self.acc = None; self.acc_t = None; self.av_acc = 0

    def passo(self, st, agora):
        if st is None:
            return []
        up, acc, hs, algo = st
        out = []
        if self.up is not None and up + 30 < self.up:
            self.reinicios.append(agora)
        self.up = up
        self.reinicios = [t for t in self.reinicios if agora - t < LOOP_JAN]
        if len(self.reinicios) >= LOOP_N and agora - self.av_loop > LOOP_REAL:
            self.av_loop = agora
            out.append("🔁 O minerador (%s) reiniciou %d vezes na última hora. Algo está errado "
                       "(versão nova ruim, placa instável ou OC). Não mexi em nada." % (algo, len(self.reinicios)))
        if self.acc is None or self.acc_t is None or acc > self.acc or up < 60:
            self.acc_t = agora
        self.acc = acc
        if hs > 0 and up > SEM_SHARE and agora - self.acc_t > SEM_SHARE and agora - self.av_acc > SEM_REAL:
            self.av_acc = agora
            out.append("⚠️ Nenhum share aceito há %d min (%s), apesar de ter hash. Pode estar minerando sem pagar. "
                       "Não mexi em nada." % ((agora - self.acc_t) // 60, algo))
        return out

def main():
    v = Vigia()
    while True:
        for m in v.passo(ler(), time.time()):
            enviar(m)
        time.sleep(60)

if __name__ == "__main__":
    main()
