# Puppet King

> Puppet King est un outil non officiel, créé par des joueurs. Il n'est ni affilié à, ni approuvé par, ni parrainé par Paradox Interactive. Crusader Kings III est une marque déposée de Paradox Interactive AB.

*[English version](README.md)*

Puppet King permet de piloter **Crusader Kings III** depuis un script Python : lancer une partie en `-debug_mode`, envoyer des commandes console en arrière-plan, faire avancer le temps, récupérer des sauvegardes propres et remettre automatiquement en place tous les fichiers du joueur à la fermeture. L'outil est conçu pour les moddeurs et les tests de mécaniques reproductibles.

## Installation

Nécessite **Windows** et **Python 3.11+**.

Le paquet n'est pas encore publié sur PyPI (prévu en v0.2). Clonez d'abord le dépôt :

```bash
git clone https://github.com/aThorigny/puppetking.git
cd puppetking
```

Paquet principal (console, temps, sauvegardes, gardien, raccourcis — aucune dépendance externe) :

```bash
pip install -e .
```

Avec la capture d'écran et l'OCR Windows (expérimental) :

```bash
pip install -e ".[screen]"
```

Vérifier l'environnement sans lancer le jeu :

```bash
python -m puppetking doctor
```

## Premier exemple

```python
from puppetking import Game

with Game.launch("MySave_1066_09_15", output="results") as game:
    game.run("observe")
    game.advance_to("1067.1.2")
    t0 = game.save("checkpoint_t0")       # sauvegardée et déplacée dans results/
    game.run("run my_test.txt")           # fichier d'effets dans votre dossier run/
    game.advance(60)                      # 60 jours, jeu en pause
    t1 = game.save("checkpoint_t1")

print(game.report)                        # fichiers du joueur remis en place
```

D'autres scripts se trouvent dans [`examples/`](examples/).

## Protection des sauvegardes

Avant de lancer CK3, le `Guardian` relève l'état du dossier `save games` et copie la sauvegarde chargée, `autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json` et `console_history.txt`. Le lancement est refusé si CK3 tourne déjà, si la sauvegarde est Ironman ou binaire, si `output` se trouve dans `save games` ou si l'espace disque libre est inférieur au double des fichiers à copier.

À la sortie du bloc `with`, les sauvegardes créées pendant la session sont déplacées dans `output` (hors de `save games` et du Steam Cloud) et chaque fichier du joueur modifié est restauré. Voir [`docs/safety.md`](docs/safety.md) pour le détail et la reprise après arrêt brutal.

## Réglage du clavier

- Le texte des commandes part en caractères Unicode (`WM_CHAR`) et ne dépend pas de la disposition du clavier.
- Les raccourcis nommés avec une lettre (`game.shortcut(...)`) passent par leur code virtuel et fonctionnent sans réglage de disposition.
- Seule la touche d'ouverture de la console dépend de la position physique (`console_scancode=0x29` par défaut, touche à gauche de `1`). Il suffit de passer `console_scancode=...` à `Game.launch(...)` si votre clavier utilise une autre touche.

Voir [`docs/keyboard.md`](docs/keyboard.md) pour les règles mesurées et les modificateurs pris en charge.

## Capture d'écran, OCR et prêts de souris (expérimental)

Fonctionnalités facultatives installées via `pip install -e ".[screen]"` :

```python
from puppetking import Game

with Game.launch("MySave_1066_09_15", output="results", mouse_policy="shared") as game:
    game.shortcut("hud_culture")
    game.screen.wait_for_text("Culture", zone=(0, 0, 960, 120))
    game.shortcut("close_window")
    with game.mouse.borrow("hover gold tooltip", max_duration=3.0) as loan:
        loan.hover(1318, 14)
        frame = game.screen.capture()
    print(game.screen.read(zone=(1100, 0, 1920, 500), image=frame))
```

- **Langue de l'OCR** : `ocr_language="auto"` (par défaut) lit la langue du jeu dans `pdx_settings.txt` et se replie sur `"en"`. Vous pouvez aussi fournir un code de langue Windows OCR explicite (`"fr"`, `"en"`, `"de"`…).
- **Politiques de souris** (`mouse_policy`) :
  - `"shared"` (par défaut) : attend que la souris physique soit immobile, émet un bip et un préavis de 3 s (annulable par la touche `Pause`), bloque la souris physique au plus `max_duration` s puis remet le curseur en place. Les crochets bas niveau (`WH_MOUSE_LL` et `WH_KEYBOARD_LL`) sont posés au premier `Mouse.borrow()` et restent en place jusqu'à `Game.close()` ou `Mouse.close()` ; hors prêt ils ne bloquent rien et ne relèvent que l'heure du dernier geste physique de la souris et la touche `Pause`.
  - `"autonomous"` : accorde le prêt immédiatement (machine dédiée) tout en gardant la minuterie de sécurité et la remise en place du curseur.
  - `"keyboard_only"` : refuse tout prêt de souris sans poser de crochet.

## Limites

- **Windows uniquement** : s'appuie sur les messages de fenêtre Win32, `SHGetKnownFolderPath`, Windows Graphics Capture, Windows OCR et des crochets bas niveau.
- **`-debug_mode` obligatoire** : pas de succès Steam lors des sessions automatisées.
- **Jamais en Ironman ni en multijoueur** : les sauvegardes Ironman ou binaires sont refusées avant le lancement.
- **Couche UI expérimentale** : la capture et l'OCR demandent une fenêtre non réduite et les dépendances `[screen]`.

## Faits mesurés

Les comportements vérifiés sur **CK3 1.21.1.1** (options de lancement, lignes de `debug.log`, touches en arrière-plan, marges de capture, service OCR hors processus) sont regroupés dans [`docs/measured-facts.md`](docs/measured-facts.md).

## Projets voisins

Puppet King complète d'autres outils de modding CK3 :

- **[pdx-test-runner](https://github.com/kaiser-chris/pdx-test-runner)** (Go, MIT) : exécute les tests scriptés du jeu sans console, gestion de sauvegardes ni capture d'écran.
- **[ck3-tiger](https://github.com/amtep/tiger)** : vérifie statiquement les fichiers d'un mod sans lancer le jeu.

Puppet King couvre l'exécution d'une vraie partie chargée : console, avance du temps, sauvegardes et lecture optionnelle de l'interface.

## Remerciements

Le code et la documentation de Puppet King ont été écrits avec l'aide d'assistants de programmation : Claude (Anthropic) et Gemini (Google). Chaque changement est relu et testé avant d'être fusionné. Aucune IA générative n'a servi à créer des images, des sons ou d'autres médias : le projet n'en contient aucun.

## Licence

[MIT](LICENSE)
