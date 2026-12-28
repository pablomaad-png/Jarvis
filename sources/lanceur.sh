#!/bin/bash
# Lanceur de Jarvis : récap, puis veille « Hey Jarvis », sans fenêtre de Terminal.
# Tout ce que Jarvis affiche est écrit dans jarvis.log, dans le dossier du projet.
# Si Jarvis plante, il est relancé automatiquement (au plus 5 fois de suite).
DOSSIER="$(cd "$(dirname "$0")/../../.." && pwd)"
export PATH="$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONUNBUFFERED=1
cd "$DOSSIER" || exit 1
# Mode d'essai : open --env JARVIS_MODE=autorisations Jarvis.app (sinon, Jarvis normal).
MODE="${JARVIS_MODE:-fond}"
case "$MODE" in fond|autorisations) ;; *) MODE=fond ;; esac
essais=0
while [ $essais -lt 5 ]; do
    /usr/bin/python3 "$DOSSIER/jarvis.py" "$MODE" >> "$DOSSIER/jarvis.log" 2>&1 && break   # arrêt normal
    essais=$((essais + 1))
    echo "Jarvis a planté, nouvel essai dans 5 secondes ($essais/5)" >> "$DOSSIER/jarvis.log"
    sleep 5
done
