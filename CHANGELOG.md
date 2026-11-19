# Journal des changements de Declic

Ce journal explique les évolutions du projet en langage simple. Les commits Git
complètent ce journal et permettent de retrouver chaque étape séparément.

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
