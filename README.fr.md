<div align="center">

<img src="docs/assets/logo.svg" alt="Logo Puppet King" width="160">

# Puppet King

### Playwright pour Crusader Kings III

**Écrivez en Python des tests de bout en bout et des expériences en jeu pour vos mods et outils CK3, sans risquer vos sauvegardes.**

[![CI](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml/badge.svg)](https://github.com/aThorigny/puppetking/actions/workflows/ci.yml)
[![Couverture des tests unitaires](https://codecov.io/gh/aThorigny/puppetking/graph/badge.svg "Tests unitaires seulement : les tests dans le vrai jeu ne sont pas comptés")](https://app.codecov.io/gh/aThorigny/puppetking)
[![PyPI](https://img.shields.io/pypi/v/puppetking)](https://pypi.org/project/puppetking/)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/aThorigny/puppetking/badge)](https://scorecard.dev/viewer/?uri=github.com/aThorigny/puppetking)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18079/badge)](https://www.bestpractices.dev/projects/18079)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6)
[![Licence : MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![CK3 1.21.1.1 et 1.21.2 testés](https://img.shields.io/badge/CK3-1.21.1.1%20%7C%201.21.2%20tested-7A1424)](docs/measured-facts.md)
![Statut : alpha](https://img.shields.io/badge/status-alpha-orange)

[Pourquoi](#pourquoi-puppet-king-) · [Installation](#installation) · [Démarrage rapide](#démarrage-rapide-en-5-minutes) · [Documentation](docs/README.md) · [Feuille de route](ROADMAP.md) · [Contribuer](#contribuer)

*[English version](README.md)*

</div>

> Puppet King est un outil non officiel, créé par des joueurs. Il n'est ni affilié à, ni approuvé par, ni parrainé par Paradox Interactive. Crusader Kings III est une marque déposée de Paradox Interactive AB.

Puppet King pilote **Crusader Kings III** depuis des scripts Python : lancer une partie en `-debug_mode`, exécuter des commandes console en arrière-plan, faire avancer les jours en jeu, récupérer des sauvegardes propres et remettre en place les fichiers du joueur à la fin de la session.

https://github.com/user-attachments/assets/b481e351-c1f0-46f6-983b-2d168845b46e

*Les commandes Python à gauche, leur effet dans le jeu à droite. Le chargement du jeu est accéléré 10×. Crusader Kings III © Paradox Interactive. Outil non officiel.*

## Pourquoi Puppet King ?

Puppet King est né pendant le développement d'outils et de contenus pour Crusader Kings III. Plus le projet grandissait, plus chaque changement devait être vérifié dans le vrai jeu : l'effet se déclenche-t-il, la valeur évolue-t-elle comme le dit le wiki, la sauvegarde se charge-t-elle encore après le dernier correctif ? Certaines mécaniques sont à peine documentées : la seule façon de savoir est de les observer en jeu, encore et encore.

Sur le web, ce problème est réglé depuis longtemps. Des outils comme **Playwright** et **Selenium** ouvrent un vrai navigateur, parcourent une vraie page et vérifient le résultat, pour que personne n'ait à refaire la même vérification à la main. Puppet King apporte cette idée à CK3 : il ouvre le vrai jeu, charge une vraie sauvegarde, pilote la console, fait avancer le temps et récupère les sauvegardes produites, puis restaure la sauvegarde chargée, les autosaves et les fichiers de réglages à la fin de la session.

Comme Playwright, il veut être deux choses à la fois :

- 🧪 **Un outil simple de tests de bout en bout** pour les créateurs de mods et de contenus, pour travailler plus vite, avec plus de contrôle et plus de sérénité.
- 🤖 **Une porte d'entrée sûre pour les agents d'IA** qui veulent piloter et observer le jeu : avec des scripts Python ou par le [serveur MCP](docs/mcp.md) optionnel, encore expérimental, dans les limites que vous fixez.

## À qui s'adresse-t-il ?

| Vous êtes... | Puppet King vous aide à... |
|---|---|
| 🛠️ **Auteur de mods** | vérifier que vos évènements et effets fonctionnent vraiment dans une partie en cours, après chaque changement et chaque correctif |
| 💻 **Développeur d'outils** | produire de vraies sauvegardes à partir de scénarios maîtrisés pour tester votre lecteur de sauvegardes, votre planificateur ou votre analyseur |
| 🔬 **Chercheur de mécaniques** | mesurer l'évolution d'une valeur sur des jours ou des années, depuis la même sauvegarde, autant de fois que nécessaire |
| 🤖 **Amateur d'IA ou d'automatisation** | donner à un agent un moyen sûr et scripté de piloter et d'observer le jeu sans toucher à votre vraie partie |

## Ce qu'il n'est pas

- 🚫 **Pas un bot.** Puppet King ne joue pas votre partie à votre place, et ce n'est pas son but.
- 🚫 **Ni pour le multijoueur, ni pour l'Ironman.** La console est désactivée en Ironman, et les sauvegardes Ironman sont refusées avant le lancement. Ne l'utilisez jamais dans une partie multijoueur : Puppet King ne sait pas détecter une session multijoueur, cette règle dépend donc de vous.
- 🚫 **Pas un mod.** Il ne modifie pas l'installation du jeu et ne distribue aucun fichier du jeu.

## Ce qu'il fait aujourd'hui

- 🔁 **Expériences reproductibles** : repartez de la même sauvegarde autant de fois qu'il le faut, comparez deux cas, et soyez prévenu quand les essais ne sont que des [copies les uns des autres](docs/experiments.md#does-the-game-replay-the-same-chance).
- ⚙️ **Aucun clic manuel** : les commandes console, l'avance du temps et les sauvegardes tournent en arrière-plan pendant que vous continuez à utiliser votre PC.
- 🛡️ **Votre vraie partie est protégée** : `Guardian` relève l'état de `save games` et copie la sauvegarde chargée, les autosaves et les fichiers du lanceur avant le démarrage, puis les restaure à la sortie. Si votre script est arrêté net, un second programme les restaure une fois le jeu fermé ; s'il n'y arrive pas, la copie reste dans `output` pour la [reprise](docs/safety.md#recovery-after-a-crash-or-interrupted-script).
- 📁 **Sauvegardes rangées à part** : les sauvegardes produites pendant la session sont déplacées dans votre dossier `output`, hors de `save games` et du Steam Cloud.
- 📝 **Des tests sans code, ou avec pytest** : décrivez un test dans un petit fichier TOML, ou écrivez-le en Python.
- 🎞️ **Un rapport à rejouer** : `report.html` liste les tests d'une série et rejoue un échec étape par étape.
- 🔎 **Des réponses dans vos sauvegardes et vos mods** : vérifiez le contenu d'une sauvegarde, comparez-en deux, et ne voyez que les erreurs ajoutées par votre mod.
- 📋 **La preuve que vos fichiers sont revenus** : `game.report` indique chaque fichier restauré, chaque sauvegarde déplacée et toute anomalie éventuelle.
- 👁️ **Lecture d'écran expérimentale** : capturer la fenêtre du jeu en arrière-plan, lire le texte avec l'OCR Windows et attendre qu'un texte donné apparaisse.

## Installation

Nécessite **Windows** et **Python 3.11+**.

Installez Puppet King depuis PyPI :

```bash
pip install puppetking
```

Pour inclure la couche expérimentale de capture d'écran et d'OCR Windows :

```bash
pip install "puppetking[screen]"
```

Pour écrire des tests avec pytest, utilisez `pip install "puppetking[pytest,screen]"`.

Pour contribuer ou lancer les tests, clonez plutôt le dépôt et suivez [`CONTRIBUTING.md`](https://github.com/aThorigny/puppetking/blob/main/CONTRIBUTING.md).

## Démarrage rapide en 5 minutes

1. **Vérifiez votre environnement** sans lancer CK3 :

   ```bash
   python -m puppetking doctor
   ```

   Assurez-vous que `ck3.exe` et le dossier utilisateur CK3 affichent `[OK]` (définissez `CK3_EXE` si besoin ; pour un autre dossier utilisateur, voir [Running Tests on a Separate Copy of the Game](docs/safety.md#running-tests-on-a-separate-copy-of-the-game)).

2. **Préparez une sauvegarde non Ironman** : vérifiez que CK3 est fermé et choisissez une sauvegarde non Ironman dans votre dossier `save games`.

3. **Récupérez le script d'exemple** : `pip` n'installe pas les exemples. Enregistrez [`advance_and_save.py`](https://raw.githubusercontent.com/aThorigny/puppetking/main/examples/advance_and_save.py) dans un dossier de votre choix (clic droit sur le lien, puis *Enregistrer le lien sous*).

4. **Lancez-le** depuis ce dossier avec le nom de votre sauvegarde (sans `.ck3`). Il fonctionne quelle que soit la date de la sauvegarde :

   ```bash
   python advance_and_save.py "MySave_1180_03_02"
   ```

5. **Consultez le résultat** : les sauvegardes produites (`checkpoint_t0.ck3`, `checkpoint_t1.ck3`) et `pilot_log.txt` se trouvent dans `results/`, tandis que votre dossier `save games` et vos fichiers du lanceur sont remis en place automatiquement.

Voici le schéma type d'un script :

```python
from puppetking import Game

with Game.launch("MySave_1180_03_02", output="results") as game:
    game.advance(30)                      # relatif : marche quelle que soit la date de la save
    t0 = game.save("checkpoint_t0")       # sauvegardée et déplacée dans results/
    game.run("run puppetking_sample.txt")  # à copier d'abord depuis examples/run/ dans votre dossier run/ de CK3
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

### Que voulez-vous faire ?

| But | Pour commencer | Guide (en anglais) |
|---|---|---|
| Écrire un test **sans code**, dans un petit fichier TOML | `python -m puppetking run my_test.ck3test.toml` | [Scénarios](docs/scenarios.md) |
| Écrire des tests en Python, avec **pytest** | `pip install "puppetking[pytest]"`, puis `python -m pytest --run-game --ck3-save NOM` | [pytest](docs/pytest.md) |
| Comprendre un test en échec, étape par étape | `report.html`, écrit à la fin d'une série pytest ; `--ck3-trace=on-failure` ajoute une capture par étape | [Rapport](docs/report.md) |
| Savoir ce qui a cassé **après une mise à jour du jeu** : Puppet King, votre mod ou un test | `python -m puppetking selfcheck --save NOM`, puis `python -m puppetking compare-runs ANCIEN NOUVEAU` | [Mises à jour du jeu](docs/game-updates.md) |
| Ne voir que les **nouvelles erreurs** de vos mods, ou trouver quels mods font planter le jeu au chargement (pas encore essayé sur un vrai plantage) | `python -m puppetking errors` (avec une référence), `python -m puppetking find-mod` | [Mods](docs/mods.md) |
| Lire une sauvegarde, vérifier son contenu, comparer deux sauvegardes | `Save.open`, `save.character`, `save.check`, `Save.diff` | [Sauvegardes](docs/saves.md) |
| Comparer des valeurs à un fichier de référence, ou les suivre dans le temps en CSV ou en graphique | `ck3_snapshot`, `track_values` | [Valeurs](docs/values.md) |
| **Comparer deux cas** sur plusieurs essais, par exemple avec et sans un événement, et mesurer la vitesse du jeu | `compare`, `compare_launches`, `measure_speed` | [Expériences](docs/experiments.md) |
| Poser une question au jeu en cours, ou savoir **pourquoi un évènement ne se déclenche pas** | `game.is_true`, `game.value`, `game.explain` | [Questions au jeu](docs/live-questions.md) |
| Connaître la durée d'une série, la suivre, être prévenu sur Discord | `python -m puppetking estimate --series NOM`, `python -m puppetking status DOSSIER` | [Chronométrage](docs/timing.md) |
| Libérer la place prise par les anciens essais | `python -m puppetking clean DOSSIER --max-runs 5` (montre le plan, ne supprime rien) | [Espace disque](docs/disk-space.md) |
| Écrire un test à partir des commandes que vous tapez dans le jeu *(expérimental)* | `python -m puppetking record my_test.ck3test.toml --save NOM` | [Enregistrement](docs/recording.md) |
| Laisser un agent d'IA piloter une session de test *(expérimental)* | `pip install "puppetking[mcp]"`, puis ajoutez le serveur à votre client IA | [Serveur MCP](docs/mcp.md) |

La capture d'écran et l'OCR demandent `pip install "puppetking[screen]"`, le plugin pytest `puppetking[pytest]` et le serveur MCP `puppetking[mcp]`. Tout le reste n'utilise que la bibliothèque standard Python.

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

Avant de lancer CK3, `Guardian` relève l'état du dossier `save games` et copie la sauvegarde chargée, `autosave*.ck3`, `last_save.ck3`, `continue_game.json`, `pdx_settings.txt`, `dlc_load.json` et `console_history.txt`. Le lancement est refusé si CK3 tourne déjà, si la sauvegarde est Ironman, si `output` se trouve dans `save games`, si une copie non restaurée existe déjà ou si l'espace disque libre est inférieur au double des fichiers à copier.

À la sortie du bloc `with`, les sauvegardes créées pendant la session sont déplacées dans `output` et chaque fichier du joueur modifié est restauré. Voir [`docs/safety.md`](docs/safety.md) pour le détail et la reprise après plantage.

## Clavier et interface expérimentale

- **Clavier** : le texte des commandes part en Unicode (`WM_CHAR`) et les raccourcis nommés à base de lettres utilisent leur code virtuel ; seule la touche d'ouverture de la console dépend de la position physique (`console_scancode=0x29` par défaut) ; voir [`docs/keyboard.md`](docs/keyboard.md).
- **Capture d'écran, OCR et prêts de souris** : installez `pip install "puppetking[screen]"` pour capturer la zone client et exécuter l'OCR Windows dans un processus isolé (avec détection automatique de la langue du jeu depuis `pdx_settings.txt`) ; les prêts de souris bornés (`"shared"`, `"autonomous"` ou `"keyboard_only"`) n'utilisent que la bibliothèque standard ; voir [`docs/api.md`](docs/api.md#screen) et [`SECURITY.md`](SECURITY.md).

## Limites

- **Windows uniquement** : s'appuie sur les messages de fenêtre Win32, `SHGetKnownFolderPath`, Windows Graphics Capture, Windows OCR et des crochets bas niveau.
- **`-debug_mode` obligatoire** : les succès Steam sont désactivés pendant les sessions automatisées.
- **Jamais en Ironman ni en multijoueur** : les sauvegardes Ironman sont refusées avant le lancement, car la console y est désactivée (les autosaves binaires se lancent, mais `Save.open()` ne les lit pas — voir [quelles sauvegardes fonctionnent](docs/getting-started.md#which-saves-work)) ; le multijoueur n'est pas détecté, c'est donc à vous de l'éviter.
- **Couche UI expérimentale** : la capture et l'OCR demandent une fenêtre non réduite et les dépendances `[screen]`.
- **Espace disque** : les sauvegardes collectées s'accumulent dans `output` ; videz-le régulièrement, ou activez le [ménage des anciens essais](docs/disk-space.md) (en anglais), désactivé par défaut.

Voir [`docs/faq.md`](docs/faq.md) pour les questions fréquentes.

## Faits mesurés

Toutes les hypothèses sur le comportement de CK3 (options de lancement, lignes de `debug.log`, touches en arrière-plan, marges de capture, service OCR hors processus) sont consignées, avec la version du jeu sur laquelle chacune a été mesurée (**CK3 1.21.1.1** ou **1.21.2**), dans [`docs/measured-facts.md`](docs/measured-facts.md).

## Feuille de route

En bref, la direction de Puppet King :

- 🚀 **Maintenant (v0.3)** : des tests sans code, un rapport HTML avec relecture pas à pas, la lecture et la vérification des sauvegardes, le suivi de valeurs et la recherche des mods qui reproduisent une erreur. L'enregistreur de scripts et le serveur MCP pour les agents d'IA sont des premières versions, encore expérimentales.
- 🔧 **En cours (v0.4)** : des fichiers du joueur remis en place même après un arrêt brutal, de bonnes réponses quand le journal du jeu se tait, un filet de sécurité après un correctif du jeu, des séries plus rapides, des expériences répétées et comparées, une seule option pour le dossier utilisateur et pour la touche de la console, et les derniers essais des parties expérimentales dans le vrai jeu. Deux études : une session sans fenêtre de jeu et la détection du multijoueur.
- 🧭 **Ensuite (v0.5)** : un premier test de votre propre mod en quelques minutes, sans écrire de code, et un travail sur le rechargement d'une sauvegarde dans d'autres langues du jeu, si leurs menus se lisent de façon fiable. Deux études passent d'abord, et une fonction ne suit que si les mesures le permettent : essayer tous les événements d'un mod, et vérifier un changement sans relancer le jeu.
- 🔭 **Plus tard** : des séries de nuit sans surveillance, une action GitHub prête à l'emploi, une galerie d'exemples de la communauté, un site de documentation et peut-être d'autres jeux Paradox.

Lisez la [feuille de route complète](ROADMAP.md) (en anglais) et dites-nous ce qui compte le plus pour vous.

## Contribuer

Puppet King est jeune, et toute aide compte : un signalement de bug, un essai sur votre disposition de clavier, un script d'exemple ou une pull request.

- Commencez par le [guide de contribution](CONTRIBUTING.md), puis cherchez les éléments marqués **good first issue** dans la [feuille de route](ROADMAP.md).
- Posez vos questions et proposez vos idées dans **[GitHub Discussions](https://github.com/aThorigny/puppetking/discussions)**.
- Signalez les bugs ou régressions après mise à jour dans **[GitHub Issues](https://github.com/aThorigny/puppetking/issues)** en joignant la sortie de `python -m puppetking doctor`, et celle de `python -m puppetking selfcheck --save NOM` après une mise à jour du jeu.

Nous cherchons notamment à connaître :

- **Vos usages** : tests de mods, expériences d'équilibrage ou enchaînements encore peu pratiques.
- **Mises à jour du jeu** : tout ce qui casse après un correctif de Crusader Kings III.
- **Claviers QWERTY et autres dispositions** : retours en jeu sur les raccourcis nommés (`game.shortcut`) et `console_scancode`.
- **Mods chargés** : essais de `Game.launch(..., mods=(...))` avec de vrais mods.

Si Puppet King vous fait gagner du temps, une étoile sur GitHub aide d'autres moddeurs à le trouver.

## Outils voisins

Puppet King fonctionne aux côtés d'autres très bons outils de la communauté de modding Paradox :

- **[ck3-tiger](https://github.com/amtep/tiger)** : un validateur statique qui cherche les erreurs dans les fichiers d'un mod sans lancer le jeu. Lancez-le d'abord, puis utilisez Puppet King pour voir comment le mod se comporte dans une vraie partie.
- **[pdx-test-runner](https://github.com/kaiser-chris/pdx-test-runner)** : lance le jeu en arrière-plan, exécute les tests scriptés du moteur et produit un rapport (son exemple porte sur Victoria 3).

Puppet King adopte un autre angle : comme Playwright pour un navigateur, il pilote une vraie partie depuis l'extérieur. Il charge une vraie sauvegarde, tape des commandes console, fait avancer le temps, récupère les sauvegardes et peut lire l'écran, puis restaure vos fichiers à la fin de la session.

## Remerciements

Le code et la documentation de Puppet King ont été écrits avec l'aide d'assistants de programmation : Claude (Anthropic) et Gemini (Google). Chaque changement est relu et testé avant d'être fusionné. Aucune IA générative n'a servi à créer des images, des sons ou d'autres médias. Le logo est adapté de l'icône *Puppet* de Lorc ([game-icons.net](https://game-icons.net/1x1/lorc/puppet.html), CC BY 3.0) ; voir [`docs/assets/CREDITS.md`](docs/assets/CREDITS.md).

## Licence

[MIT](LICENSE)
