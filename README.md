# Jarvis

Un assistant vocal en français pour Mac. Tu dis « Hey Jarvis », tu parles, il répond à voix haute et affiche des cartes autour d'une orbe animée. Il réfléchit avec Claude, via Claude Code.

## Ce qu'il sait faire

- **Discuter à la voix** : mot de réveil, transcription sur le Mac avec Whisper, possibilité de lui couper la parole.
- **Montrer** : courbes, formules, schémas et quiz cliquables autour de l'orbe.
- **Aider au quotidien** : météo, calendrier, rappels, minuteurs, applications, musique.
- **Préparer des messages** : il relit le brouillon et n'envoie que si tu dis « envoie ».
- **Regarder et piloter l'écran**, seulement quand tu le demandes.
- **Aider à réviser** : explications, quiz, fiches en répétition espacée, notes et emploi du temps École Directe.
- **Se souvenir** : sa mémoire est rangée dans des notes Obsidian que tu peux lire et corriger.
- **Suivre un stock Vinted** et rédiger des annonces (il ne publie rien).
- **Répondre depuis l'iPhone**, grâce à Tailscale.

## Installation

Il faut un Mac, Python 3.9 et [Claude Code](https://claude.com/claude-code) installé et connecté à ton compte. Le projet a été développé sur un Mac Apple Silicon.

```bash
git clone https://github.com/pablomaad-png/Jarvis.git
cd Jarvis
python3 -m pip install -r requirements.txt
cp config.exemple.ini config.ini
python3 jarvis.py
```

Mets ton prénom et ta ville dans `config.ini`. macOS te demandera d'autoriser le micro, puis d'autres accès selon ce que tu utilises.

| Commande | Effet |
|---|---|
| `python3 jarvis.py` | conversation dans le Terminal |
| `python3 jarvis.py briefing` | récap, puis veille « Hey Jarvis » |
| `python3 jarvis.py voix` | liste des voix françaises |
| `python3 jarvis.py ecoledirecte` | connexion à École Directe |

### En option

- **Voix sans internet** : place un modèle [Piper](https://github.com/OHF-Voice/piper1-gpl) français (`fr_FR-….onnx` et son `.onnx.json`) dans `voix_locales/`.
- **Reconnaître ta voix** : place un modèle WeSpeaker ResNet34 au format ONNX dans `modeles_voix/wespeaker_resnet34.onnx`.
- **Application Mac** : les sources du lanceur sont dans `sources/`. `Jarvis.app` n'est pas fournie.

## Vie privée

- La reconnaissance vocale se fait sur le Mac.
- Tes demandes, les souvenirs utiles et les captures d'écran que tu demandes sont envoyés à Claude.
- Avec la voix « internet », le texte des réponses est envoyé au service vocal de Microsoft. Pour la météo, la ville ou une position arrondie est envoyée à Open-Meteo.
- Le mot de passe École Directe est rangé dans le Trousseau du Mac, jamais dans un fichier.
- `config.ini`, la mémoire, les journaux, l'empreinte de voix et les clés sont ignorés par Git.

Les actions autorisées se règlent dans `actions.ini`.

## Bon à savoir

C'est un projet personnel, sans lien avec Anthropic, École Directe, Vinted ou Microsoft. L'accès à École Directe n'est pas officiel et peut cesser de marcher.

## Licence

[MIT](LICENSE). KaTeX, inclus dans `interface/katex`, garde sa [propre licence](interface/katex/LICENSE).
