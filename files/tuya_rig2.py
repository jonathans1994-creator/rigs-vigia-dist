#!/usr/bin/env python3
"""Le o consumo (W) da tomada Tuya da Rig 2 pela nuvem e anota em
/home/user/watts_hist.jsonl (o bot usa isso no lugar da estimativa).
Roda na Rig 1 (que ja tem as chaves em /home/user/.env, nunca impressas).
Uso: tuya_rig2.py        (1 leitura; agendar a cada 5 min)"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tuya_watts2 as t

HIST = "/home/user/watts_hist.jsonl"
NOME = "R95900"   # trecho do nome da tomada no app


def main():
    k = t.token()
    r = t._req("GET", "/v1.0/iot-01/associated-users/devices", k)
    ds = [d for d in (r.get("result") or {}).get("devices") or []
          if NOME in str(d.get("name"))]
    if not ds:
        sys.exit("tomada da rig 2 nao encontrada")
    w = t.watts(t.ler(ds[0]["id"]))
    with open(HIST, "a") as f:
        f.write(json.dumps({"rig": "rig2", "t": int(time.time()), "w": w}) + "\n")
    print("rig2", w, "W")


if __name__ == "__main__":
    main()
