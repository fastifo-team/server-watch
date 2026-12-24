# Surveillance des serveurs

**Il contrôle chaque minute les serveurs d'une entreprise, essaie ses sauvegardes en les restaurant, et envoie un seul message clair quand quelque chose casse.**

[English version](README.md). Une démonstration de [Fastifo](https://fastifo.com) : l'entreprise Orvane est inventée, et ses serveurs tournent sur votre propre machine.

![La page pendant une panne : ce qui ne marche plus, le message envoyé, et 90 jours d'historique](docs/fr.png)

## Ce que ça change

- **Un message qui sert à agir.** Ce qui est en panne, depuis quand, et quoi faire en premier, écrit à l'avance par la personne qui sait. Un message par panne, pas un par minute.
- **Des sauvegardes essayées.** Chaque nouvelle sauvegarde est vraiment restaurée, et ses lignes sont comptées. Un fichier coupé par un disque plein se voit la nuit même, pas le jour où l'on en a besoin.
- **Des ennuis vus à l'avance.** Un certificat qui va expirer, un disque qui se remplit, un travail de nuit qui ne tourne plus.
- **Pas de fausses alertes.** Un seul échec ne prouve rien : il attend le deuxième. Et quand c'est la surveillance qui perd le réseau, elle n'accuse personne.
- **Un rapport chaque mois,** écrit pour des gens qui n'ont jamais vu un serveur.

## L'essayer

Il faut Linux ou un Mac, avec Python 3.11 ou plus récent, et rien d'autre.

```bash
git clone https://github.com/fastifo-team/server-watch.git
cd server-watch
python3 app.py --lang fr
```

Ouvrez ensuite http://127.0.0.1:8000 et cassez un service. Sa ligne passe au rouge, et la page montre le message que l'équipe recevrait. Réparez-le : un deuxième message dit combien de temps la panne a duré.

Les sites, le serveur d'e-mails, la sauvegarde et le travail de nuit de la démonstration sont de petits programmes sur votre machine : ils s'arrêtent vraiment, et les contrôles le découvrent vraiment. Seuls le certificat et le disque sont joués.

![Le rapport du mois : une interruption, et trois ennuis vus à temps](docs/detail-fr.png)

## Sur vos serveurs

Tout est dit dans un seul fichier. Copiez [watch.toml](watch.toml), changez les adresses, puis :

```bash
python3 app.py check watch.toml
```

Il dit ce que chaque service a répondu, et écrit les pages dans le dossier `public`.

| Il sait contrôler | Et trouve |
|---|---|
| Une page web | une erreur, une réponse lente, ou une page qui a perdu son contenu |
| Un certificat | celui qui est refusé, ou qui va expirer |
| Un port | un serveur d'e-mails ou une base de données qui n'accepte plus personne |
| Un disque, ici ou sur un autre serveur | celui qui se remplit, et le jour où il sera plein |
| Une sauvegarde | aucune cette nuit, une qui ne se restaure pas, ou une qui a diminué de moitié |
| Un travail programmé | le silence, alors qu'il aurait dû finir |
| Tout le reste | tout module écrit pour Nagios fonctionne |

Le dossier [deploy](deploy) contient de quoi le lancer chaque minute sous Linux, sans le droit d'écrire ailleurs que dans son propre dossier. Les pages qu'il écrit sont de simples fichiers : n'importe quel serveur web peut les montrer, de préférence un serveur qui n'est pas surveillé. `status.json` dit la même chose aux autres programmes.

## Quand ça se passe mal

| Ce qui arrive | Ce que fait la surveillance |
|---|---|
| Un contrôle échoue une fois | Personne n'est dérangé. Une panne est crue au deuxième échec de suite, et datée du premier |
| Tout tombe en même temps | Un seul message |
| Son propre réseau est coupé | Elle le dit sur sa page, et ne met aucun serveur en cause |
| C'est le serveur d'e-mails qui est en panne | La messagerie de l'équipe reçoit le message ; l'e-mail est gardé et réessayé |
| Une panne dure | Elle est rappelée une fois par jour |
| Un des contrôles plante | C'est signalé, et les autres continuent |

## Dans votre entreprise

Nous écririons les contrôles et, surtout, le « à faire d'abord » de chaque service avec les personnes qui les réparent aujourd'hui.

Essayé pour de vrai : les pages web, les certificats, les ports, la restauration de sauvegardes SQLite, et l'e-mail à travers un petit serveur à nous. Écrit, mais pas encore essayé sur de vraies machines : lire un disque à travers SSH, restaurer d'autres bases de données avec votre propre commande, et les deux fichiers Linux, seulement vérifiés par l'outil du système. Les pages n'ont pas de connexion : c'est votre serveur web qui décide qui peut les voir.

## À l'intérieur

Du Python, avec sa seule bibliothèque standard. Le code et ses commentaires sont en anglais.

| Fichier | Ce qu'il contient |
|---|---|
| [watch.toml](watch.toml), [settings.py](settings.py) | Ce qui est surveillé et qui est prévenu ; une erreur dedans est expliquée |
| [probes.py](probes.py) | Les contrôles, une fonction pour chacun |
| [rounds.py](rounds.py) | Une tournée : tout regarder, remarquer ce qui a changé |
| [alerts.py](alerts.py) | L'e-mail, et la messagerie d'équipe (Slack, Mattermost, Google Chat) |
| [history.py](history.py), [store.py](store.py) | Les interruptions et les chiffres de chaque jour, gardés dans SQLite |
| [publish.py](publish.py), [pages.py](pages.py), [texts.py](texts.py), [words.py](words.py) | Les pages et les rapports, en français et en anglais |
| [app.py](app.py), [demo.py](demo.py) | Les commandes, et les serveurs que l'on peut casser |
| [web.py](web.py), [i18n.py](i18n.py) | La petite base commune à nos démonstrations |

`python3 -m unittest` lance les 70 tests.

## Contact

Sauriez-vous que la sauvegarde de cette nuit est vide ? [Écrivez-nous](https://fastifo.com/contact).

© 2026 Fastifo. Vous pouvez lire et exécuter ce code pour juger de notre travail. Pour tout autre usage, [demandez-nous](LICENSE).
