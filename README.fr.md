<div align="center">

<img src="docs/assets/logo.svg" alt="Logo Puppet King" width="120">

# Puppet King

**Pilotez Crusader Kings III depuis Python, sans risquer vos sauvegardes**

[![CI](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml/badge.svg)](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6)
[![Licence : MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![CK3 1.21.1.1 testé](https://img.shields.io/badge/CK3-1.21.1.1%20tested-7A1424)](docs/measured-facts.md)
![Statut : alpha](https://img.shields.io/badge/status-alpha-orange)

[Installation](#installation) · [Démarrage rapide](#démarrage-rapide-en-5-minutes) · [Documentation](docs/README.md) · [Retours](#retours)

*[English version](README.md)*

</div>

> Puppet King est un outil non officiel, créé par des joueurs. Il n'est ni affilié à, ni approuvé par, ni parrainé par Paradox Interactive. Crusader Kings III est une marque déposée de Paradox Interactive AB.

<!-- ![Puppet King exécutant un test scripté](docs/assets/demo.gif) -->

Puppet King permet de piloter **Crusader Kings III** depuis des scripts Python : lancer une partie en `-debug_mode`, exécuter des commandes console en arrière-plan, faire avancer les jours en jeu, récupérer des sauvegardes propres et remettre automatiquement en place tous les fichiers du joueur à la fermeture.

## Pourquoi Puppet King ?

- **Expériences reproductibles** : relancez dix fois le même scénario à partir de la même sauvegarde et comparez les résultats.
- **Aucun clic manuel** : les commandes console, l'avance du temps et les sauvegardes tournent en arrière-plan pendant que vous continuez à utiliser votre PC.
- **Sans risque pour votre vraie partie** : `Guardian` relève l'état de `save games` et copie vos sauvegardes et fichiers du lanceur avant le démarrage, puis les restaure à la sortie.
- **Sauvegardes rangées à part** : les sauvegardes produites pendant la session sont déplacées dans votre dossier `output`, hors de `save games` et du Steam Cloud.
- **Rapport de fin de session** : `game.report` indique chaque fichier restauré, chaque sauvegarde déplacée et toute anomalie éventuelle.

## Installation

Nécessite **Windows** et **Python 3.11+**.

Le paquet n'est pas encore publié sur PyPI (prévu en v0.2). Clonez le dépôt et installez-le en mode éditable :

```bash
git clone https://github.com/aThorigny/puppetking.git
cd puppetking
pip install -e .
```

Pour inclure la couche expérimentale de capture d'écran et d'OCR Windows :

```bash
pip install -e ".[screen]"
```

## Démarrage rapide en 5 minutes

1. **Vérifiez votre environnement** sans lancer CK3 :

   ```bash
   python -m puppetking doctor
   ```

   Assurez-vous que `ck3.exe` et le dossier utilisateur CK3 affichent `[OK]` (définissez `CK3_EXE` ou `CK3_USER_DIR` si besoin).

2. **Préparez une sauvegarde non Ironman** : vérifiez que CK3 est fermé et choisissez une sauvegarde non Ironman dans votre dossier `save games`.

3. **Lancez le script d'exemple** : ouvrez [`examples/advance_and_save.py`](examples/advance_and_save.py), remplacez `SAVE_NAME` par le nom de votre sauvegarde (sans `.ck3`), puis exécutez :

   ```bash
   python examples/advance_and_save.py
   ```

4. **Consultez le résultat** : les sauvegardes produites (`checkpoint_t0.ck3`, `checkpoint_t1.ck3`) et `pilot_log.txt` se trouvent dans `results/`, tandis que votre dossier `save games` et vos fichiers du lanceur sont remis en place automatiquement.

Voici le schéma type d'un script :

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

Voir [`docs/getting-started.md`](docs/getting-started.md) pour le guide pas à pas et [`examples/README.md`](examples/README.md) pour d'autres scripts prêts à l'emploi.

## Fonctionnalités

| Cœur (aucune dépendance) | Couche d'interface expérimentale |
|---|---|
| Lancement en arrière-plan en `-debug_mode` et commandes console ([API](docs/api.md#game)) | Capture de la fenêtre en arrière-plan via Windows Graphics Capture ([API](docs/api.md#screen)) |
| Avance du temps en pause (`advance`, `advance_to`) et lecture de `debug.log` ([API](docs/api.md#game)) | OCR Windows hors processus avec détection automatique de la langue ([API](docs/api.md#screen)) |
| Collecte des sauvegardes, contrôle de `meta_date` et isolation des sorties ([API](docs/api.md#game)) | Comparaison floue et `wait_for_text` avec capture en cas d'échec ([API](docs/api.md#screen)) |
| Sauvegarde, restauration et reprise après plantage via `Guardian` ([Sécurité](docs/safety.md)) | Prêts de souris bornés avec arrêt par `Pause` et retour du curseur ([API](docs/api.md#mouse), [Sécurité](SECURITY.md)) |
| Commandes console indépendantes du clavier et raccourcis nommés ([Clavier](docs/keyboard.md)) | Exemple complet de lecture d'interface et d'infobulle ([Exemples](examples/README.md)) |
| Diagnostic d'environnement via `python -m puppetking doctor` ([Démarrage](docs/getting-started.md)) | — |

Seules la capture d'écran et l'OCR demandent `pip install -e ".[screen]"` ; les prêts de souris et les raccourcis nommés n'utilisent que la bibliothèque standard Python.

## Fonctionnement

```mermaid
flowchart LR
    A["Script Python"] --> B["Game.launch"]
    B --> C["Guardian (instantané et copies)"]
    C --> D["CK3 en -debug_mode (console en arrière-plan)"]
    D --> E["Sauvegardes déplacées dans output/"]
    E --> F["Fichiers du joueur restaurés"]
```

## Protection des sauvegardes

Avant de lancer CK3, `Guardian` relève l'état du dossier `save games` et copie la sauvegarde chargée, `autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json` et `console_history.txt`. Le lancement est refusé si CK3 tourne déjà, si la sauvegarde est Ironman ou binaire, si `output` se trouve dans `save games`, si une copie non restaurée existe déjà ou si l'espace disque libre est inférieur au double des fichiers à copier.

À la sortie du bloc `with`, les sauvegardes créées pendant la session sont déplacées dans `output` et chaque fichier du joueur modifié est restauré. Voir [`docs/safety.md`](docs/safety.md) pour le détail et la reprise après plantage.

## Clavier et interface expérimentale

- **Clavier** : le texte des commandes part en Unicode (`WM_CHAR`) et les raccourcis nommés à base de lettres utilisent leur code virtuel ; seule la touche d'ouverture de la console dépend de la position physique (`console_scancode=0x29` par défaut) — voir [`docs/keyboard.md`](docs/keyboard.md).
- **Capture d'écran, OCR et prêts de souris** : installez `pip install -e ".[screen]"` pour capturer la zone client et exécuter l'OCR Windows dans un processus isolé (avec détection automatique de la langue du jeu depuis `pdx_settings.txt`) ; les prêts de souris bornés (`"shared"`, `"autonomous"` ou `"keyboard_only"`) n'utilisent que la bibliothèque standard — voir [`docs/api.md`](docs/api.md#screen) et [`SECURITY.md`](SECURITY.md).

## Limites

- **Windows uniquement** : s'appuie sur les messages de fenêtre Win32, `SHGetKnownFolderPath`, Windows Graphics Capture, Windows OCR et des crochets bas niveau.
- **`-debug_mode` obligatoire** : les succès Steam sont désactivés pendant les sessions automatisées.
- **Jamais en Ironman ni en multijoueur** : les sauvegardes Ironman ou binaires sont refusées avant le lancement, car la console y est désactivée.
- **Couche UI expérimentale** : la capture et l'OCR demandent une fenêtre non réduite et les dépendances `[screen]`.

Voir [`docs/faq.md`](docs/faq.md) pour les questions fréquentes.

## Faits mesurés

Les comportements vérifiés sur **CK3 1.21.1.1** (options de lancement, lignes de `debug.log`, touches en arrière-plan, marges de capture, service OCR hors processus) sont regroupés dans [`docs/measured-facts.md`](docs/measured-facts.md).

## Retours

Puppet King est en **alpha** et vos retours sur des cas réels sont précieux. Nous cherchons notamment à savoir :

- **Vos usages** : tests de mods, expériences d'équilibrage ou enchaînements encore peu pratiques.
- **Mises à jour du jeu** : tout ce qui casse après un correctif de Crusader Kings III.
- **Claviers QWERTY et autres dispositions** : retours en jeu sur les raccourcis nommés (`game.shortcut`) et `console_scancode`.
- **Mods chargés** : essais de `Game.launch(..., mods=(...))` avec de vrais mods.

Pour nous joindre :

- Posez vos questions et proposez vos idées dans **[GitHub Discussions](https://github.com/aThorigny/puppetking/discussions)**.
- Signalez les bugs ou régressions après mise à jour dans **[GitHub Issues](https://github.com/aThorigny/puppetking/issues)** en joignant la sortie de `python -m puppetking doctor`.

## Feuille de route

- **v0.2** : publication de Puppet King sur PyPI (`pip install puppetking`).
- **Mesures en jeu** : vérifier les points marqués `[?]` dans [`docs/measured-facts.md`](docs/measured-facts.md) (commandes console répétées, stabilité de l'OCR après un prêt de souris, raccourcis lettres en QWERTY, chargement de mods via `dlc_load.json` et années bissextiles).
- **Plus tard** : site de documentation dédié.

## Projets voisins

Puppet King complète d'autres outils de modding CK3 :

- **[pdx-test-runner](https://github.com/kaiser-chris/pdx-test-runner)** (Go, MIT) : exécute les tests scriptés du jeu sans console, gestion de sauvegardes ni capture d'écran.
- **[ck3-tiger](https://github.com/amtep/tiger)** : vérifie statiquement les fichiers d'un mod sans lancer le jeu.

Puppet King couvre l'exécution d'une vraie partie chargée : console, avance du temps, sauvegardes et lecture optionnelle de l'interface.

## Remerciements

Le code et la documentation de Puppet King ont été écrits avec l'aide d'assistants de programmation : Claude (Anthropic) et Gemini (Google). Chaque changement est relu et testé avant d'être fusionné. Aucune IA générative n'a servi à créer des images, des sons ou d'autres médias. Le logo est adapté de l'icône *Puppet* de Lorc ([game-icons.net](https://game-icons.net/1x1/lorc/puppet.html), CC BY 3.0) ; voir [`docs/assets/CREDITS.md`](docs/assets/CREDITS.md).

## Licence

[MIT](LICENSE)
