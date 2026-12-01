# Journal des changements de Declic

## 2026-11-23 — Sous-titres indépendants par clip

- Chaque clip possède ses propres sous-titres relatifs, sa taille et sa position ; les projets v1 sont migrés en recadrant leurs sous-titres globaux sur chaque clip.
- La transcription extrait uniquement l'audio du clip choisi avant Faster-Whisper, ce qui limite le travail à l'intervalle sélectionné.
- Ajout d'un éditeur visuel avec aperçu grand format, lecture bornée au clip et réglages de texte, taille et position (bas par défaut).
- L'aperçu et l'export utilisent uniquement les sous-titres du clip concerné.

## 2026-11-23 — Format vertical sans couper l’image

- L’export Shorts/Reels conserve désormais toute l’image en 1080 × 1920 ; un fond
  flouté remplit les espaces au-dessus et au-dessous (ou sur les côtés), sans couper
  le cadrage original. Les sous-titres restent incrustés au-dessus de l’image.
- L’arrière-plan flouté est traité à basse résolution et l’encodage H.264 utilise
  le preset rapide pour réduire le temps d’export.
- Vérification : tests unitaires et export FFmpeg réel avec/sans sous-titres.

## 2026-11-23 — Sous-titres automatiques modifiables et incrustés

- Ajout de la transcription locale Faster-Whisper en arrière-plan, avec détection automatique de la langue.
- Ajout d’un éditeur de sous-titres pour corriger textes et horaires et ajouter ou supprimer des lignes.
- Les sous-titres sont enregistrés dans les projets JSON ; les anciens projets restent compatibles.
- FFmpeg incruste les phrases qui intersectent chaque clip, après recalage de leurs horaires relativement au début du clip.
- Vérifications : tests de compatibilité et de persistance, éditeur Qt, SRT recalé et export FFmpeg avec sous-titres.


## 2026-11-23 — Export des clips vidéo

- Ajout de l'export en MP4 H.264/AAC par FFmpeg, dans un fil d'arrière-plan avec
  progression et annulation, vers `clips` à côté de la source par défaut.
- Les noms `clip_001.mp4`, etc. sont modifiables ; l'interface permet d'exporter
  un clip sélectionné ou toute la liste et refuse les fichiers existants.
- Les sorties sont encodées dans des fichiers temporaires puis publiées sans
  écrasement ; les fichiers temporaires sont supprimés après erreur ou annulation.
- Les clips sont exportés en 1080 × 1920 vertical : l'image entière est centrée
  devant un arrière-plan flouté, sans recadrer le sujet. Vérifications : tests de
  validation du service, interface et export FFmpeg d'intégration.


## 2026-11-23 — Sauvegarde et réouverture des projets

- Ajout d'un format de projet JSON versionné qui conserve le chemin absolu de la
  vidéo source ainsi que les bornes et numéros des clips.
- Ajout des commandes pour enregistrer et rouvrir un projet ; la réouverture
  restaure la vidéo et la liste des clips, et signale les projets invalides ou
  dont la vidéo source est introuvable sans remplacer la session courante.
- Vérifications : tests de sérialisation, de validation et des commandes de la
  fenêtre principale.


Ce journal explique les évolutions du projet en langage simple. Les commits Git
complètent ce journal et permettent de retrouver chaque étape séparément.

## 2026-11-21 — Fond de l'aperçu indépendant

- L'aperçu des clips utilise désormais le même rendu opaque noir et la même
  surface vidéo personnalisée que le lecteur principal, au lieu d'un `QVideoWidget`
  pouvant apparaître blanc selon le système graphique.
- Vérification : test du widget de rendu et du sink vidéo de l'aperçu.

## 2026-11-21 — Métadonnées vidéo structurées

- Ajout du modèle immuable `VideoInfo` pour représenter la durée et les dimensions
  analysées ; le service et l'interface utilisent désormais ses champs nommés
  plutôt qu'un dictionnaire.
- Vérification : tests du modèle et du résultat du service d'analyse.

## 2026-11-21 — Préparation et aperçu de plusieurs clips

- Ajout d'une liste de segments avec ajout à partir des repères, suppression et
  renumérotation ; les clips sont réinitialisés au changement de vidéo.
- Ajout d'un aperçu dans un lecteur séparé, borné aux temps du clip et utilisant
  la source d'origine. Son lancement met la VOD en pause sans déplacer sa position.
- Ajout des libellés français et de tests Qt hors écran pour les clips, la liste,
  l'aperçu et les limites de lecture.


## 2026-11-20 — Repères de début et de fin

- Ajout de boutons pour mémoriser le début et la fin d'un clip à la position
  courante de la vidéo ; les temps choisis sont affichés sous la frise.
- Les repères restent dans l'ordre et sont effacés au chargement d'une vidéo.
- Les libellés suivent la langue choisie dans l'application.
- La frise et ses repères sont regroupés dans `app/ui/video_timeline.py` ; le
  lecteur conserve la lecture vidéo et échange avec la frise par signaux.

## 2026-11-19 — Frise de navigation vidéo

- Ajout sous l'image d'une frise qui affiche le temps courant et la durée totale.
- Le curseur suit la lecture et permet de déplacer la vidéo à la position choisie.
- Un clic sur la frise rejoint directement le temps correspondant ; le glissement
  de la poignée reste également disponible.
- La frise est réinitialisée au chargement d'une nouvelle vidéo et reste inactive
  tant que sa durée n'est pas connue. Le rechargement du même fichier conserve sa
  durée, même si Qt ne renvoie pas de nouveau signal de durée.
- La navigation réutilise le lecteur Qt et ne charge pas la vidéo entière en mémoire.
- Vérifications : compilation Python et tests Qt hors écran du temps, de la durée,
  de la position et de la recherche.

## 2026-11-19 — Nettoyage du code d'affichage vidéo

- Suppression d'une opération sur le rectangle cible qui ne modifiait pas sa taille.
- Le peintre est fermé à la fin de `paintEvent`, à l'endroit où il est créé.
- Ajout de `clear_frame()` pour regrouper l'effacement de l'image et le redessin
  du fond noir.
- Vérifications : compilation Python, rendu play/pause, aperçu vidéo en pause et
  effacement de la source.

## 2026-11-19 — Pictogrammes visibles et rendu stable du lecteur

- L'image vidéo et les pictogrammes play/pause sont peints dans une même surface
  Qt. Cela supprime l'ancien empilement de `QVideoWidget` et d'un calque manuel,
  susceptible de provoquer des artefacts lors du déplacement de la fenêtre sous
  Wayland.
- Les pictogrammes sont dessinés en formes vectorielles Qt : leur affichage ne
  dépend ni des polices installées, ni de caractères Unicode.
- Vérifications : l'image vidéo est reçue par `QVideoSink`, le premier aperçu
  s'arrête en pause, un clic déclenche la lecture et le lecteur suit le
  redimensionnement de la fenêtre.

## 2026-11-18 — Correction de l'intégration du lecteur vidéo

- La fenêtre principale passe explicitement `self` comme parent au lecteur
  (`VideoPlayer(self)`) et l'ajoute à son layout vertical : le lecteur reste donc
  dans la fenêtre principale.
- Le calque qui contient l'image et son indicateur possède une taille minimale
  de 480 × 270 pixels et peut s'agrandir avec la fenêtre. Sans cette contrainte,
  Qt pouvait réduire le calque à presque zéro et faire disparaître le carré noir.
- L'indicateur est rendu au-dessus de la vidéo, au centre. Seul le pictogramme
  laisse passer les clics ; le clic gauche sur la vidéo peut ainsi toujours
  lancer ou arrêter la lecture.
- Lorsqu'une vidéo est chargée, le lecteur décode temporairement l'image,
  s'arrête à la première image valide et l'affiche avec le triangle de lecture.
- En lecture, le symbole pause est affiché brièvement ; en pause, le triangle
  reste visible. Effacer la source cache l'indicateur.

## Historique antérieur documenté — lecteur et fenêtre

Ces éléments existaient avant la création de l'historique Git de Declic. Ils
sont listés pour expliquer le code déjà présent, sans prétendre qu'ils avaient
été enregistrés dans des commits Git auparavant :

- la fenêtre principale permet de sélectionner une vidéo et d'afficher son
  chemin et ses métadonnées ;
- le sélecteur de langue bascule entre anglais et français ;
- l'analyse des métadonnées est effectuée par un worker en arrière-plan ;
- le lecteur Qt lit la vidéo, conserve une surface noire et bascule lecture/
  pause sur clic gauche ;
- le premier aperçu vidéo et l'indicateur central utilisent les signaux du
  lecteur multimédia et un minuteur Qt.
