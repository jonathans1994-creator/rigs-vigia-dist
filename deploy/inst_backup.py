import os
d="/etc/systemd/system/"
open(d+"backup-scripts.service","w").write("[Unit]\nDescription=Copia semanal dos scripts (sem segredos)\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 /home/user/backup_scripts.py\n")
open(d+"backup-scripts.timer","w").write("[Unit]\nDescription=Copia semanal dos scripts\n[Timer]\nOnCalendar=Sun *-*-* 03:20:00\nPersistent=true\n[Install]\nWantedBy=timers.target\n")
os.system("systemctl daemon-reload && systemctl enable --now backup-scripts.timer && echo timer-ok")
