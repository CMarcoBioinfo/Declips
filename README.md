# Declips

Application de bureau Python/PySide6 pour sélectionner et prévisualiser une
vidéo et consulter ses métadonnées. Les clips préparés peuvent être enregistrés
et rouverts dans un projet JSON Declips (`.declips.json`; les anciens fichiers `.declic.json` restent compatibles). Les clips peuvent aussi
être exportés ensemble dans plusieurs formats et profils de qualité.

## Télécharger une VOD Twitch

Le bouton **Télécharger une VOD Twitch** accepte le nom d’une chaîne ou une URL comme `https://www.twitch.tv/asghans`, affiche les VOD disponibles et télécharge celle que vous choisissez. Le dossier initial est le dossier **Téléchargements** du système (ou `~/Downloads` si le système ne le fournit pas) ; il peut être modifié avant le téléchargement. La progression et l’annulation sont disponibles. À la fin, la vidéo est ouverte directement dans Declips.

Le téléchargement utilise yt-dlp. Installez les dépendances de base avec `pip install -r requirements.txt`. Declips n’intègre pas de connexion Twitch ni de cookies : seules les VOD accessibles publiquement sans autorisation supplémentaire sont prises en charge. Les VOD privées, réservées aux abonnés ou autrement protégées ne pourront pas être téléchargées. Respectez les droits d’auteur et les conditions d’utilisation de Twitch.

## Exporter des clips

Le bouton **Exporter les clips** exporte toujours tous les clips de la liste,
même si un seul est sélectionné. Le dossier proposé par défaut est `clips`
à côté de la vidéo source. Vous pouvez choisir un autre dossier et modifier le nom,
le format, la qualité et l’orientation de chaque clip avant l’export. L’orientation
paysage modifie le cadre de sortie sans tourner la vidéo source. Les choix d’export,
le dossier de destination et les préférences d’interface sont conservés entre les lancements.
Les noms initiaux sont
`clip_001.mp4`, `clip_002.mp4`, etc. et leur extension suit le format choisi. Les
fichiers existants ne sont jamais remplacés. La progression et l'annulation sont
disponibles pendant le traitement en arrière-plan.

FFmpeg doit être installé et accessible dans le `PATH`, avec les encodeurs
correspondant au format sélectionné. Les formats proposés sont :

- **MP4 H.264/AAC** : meilleure compatibilité avec les appareils et plateformes ;
  c'est le format par défaut.
- **MP4 H.265/HEVC/AAC** : peut réduire la taille à qualité comparable, mais certains
  appareils et logiciels anciens ne le lisent pas.
- **WebM VP9/Opus** : adapté au Web ; l'encodage VP9 est généralement plus lent.

Les profils sont **480p**, **720p** et **1080p**. Le choix de l’orientation est
indépendant : **portrait (vertical)** ou **paysage (horizontal)**. En portrait,
les tailles sont respectivement 480 × 854, 720 × 1280 et 1080 × 1920 ; en paysage,
les dimensions sont inversées. Les valeurs par défaut sont 1080p et portrait.
La qualité est réglée par une valeur CRF propre à chaque codec : une image
plus complexe peut donc produire un fichier plus gros, et aucune taille exacte n'est
garantie. Une résolution inférieure réduit le niveau de détail et la taille. L’image
entière est conservée, centrée dans le cadre ; un agrandissement flouté de la vidéo
remplit l’arrière-plan vertical sans couper les bords de l’image principale. Les
sous-titres incrustés sont adaptés à la résolution choisie.

## Sous-titres automatiques et modifiables

L’installation de base se fait avec `pip install -r requirements.txt`. Pour activer la transcription automatique, installez les dépendances facultatives avec `pip install -r requirements-transcription.txt` et installez FFmpeg. Sélectionnez un clip et choisissez **Générer les sous-titres** : seul son intervalle audio est extrait et transcrit. Le modèle `small` est sélectionné par défaut ; vous pouvez choisir `tiny`, `base`, `medium` ou `large-v3` selon vos besoins en vitesse/précision (les grands modèles nécessitent plus de temps, mémoire et espace de téléchargement). Les besoins varient selon la machine et les applications ouvertes. Choisissez aussi la langue ou la détection automatique. Le modèle choisi est téléchargé par Faster-Whisper à sa première utilisation ; les réglages sont mémorisés. La transcription utilise le CPU et la détection de parole (VAD). Les horaires générés sont relatifs au clip. **Modifier les sous-titres** ouvre un aperçu visuel grand format avec édition du texte et du minutage (format `HH:MM:SS.mmm`), ainsi que les réglages de taille, de couleur et de position. La couleur peut être choisie par sous-titre ou appliquée à tous ; la position initiale est en bas.

Chaque clip conserve ses propres sous-titres et réglages dans le projet JSON v2. Les anciens projets v1 avec sous-titres globaux sont migrés en les recadrant sur les clips et en convertissant leurs horaires en temps relatifs. À l’export, seuls les sous-titres du clip concerné sont incrustés. FFmpeg doit inclure le filtre `subtitles` (libass) ; la couleur choisie est conservée à l’aperçu et à l’export, avec un contour sombre. Le bouton **Ajouter une police…** importe des fichiers `.ttf`, `.otf` ou `.ttc` : ils sont conservés par Declips pour être employés dans l’aperçu et transmis au filtre libass pendant l’export. Pour partager un export avec un autre ordinateur, fournissez également la police utilisée si elle n’y est pas installée.

## Lancer l'application

Depuis la racine du projet, installez les dépendances de base et lancez :

```bash
pip install -r requirements.txt
```

Puis démarrez l'application :

```bash
python main.py
```

## Historique pédagogique

- `CHANGELOG.md` résume les fonctionnalités et explique les corrections.
- `git log --oneline` liste les étapes enregistrées.
- Chaque changement doit rester petit et recevoir un message de commit qui
  décrit clairement le comportement modifié.

Les vidéos, environnements Python et caches locaux sont exclus de Git par
`.gitignore`.
