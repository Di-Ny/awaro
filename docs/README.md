# Documentation

Licence : [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

La documentation Awaro est rangée en trois familles, reconnaissables au début
du nom de fichier :

| Famille | Préfixe | Ce que vous y trouvez |
|---|---|---|
| **Tutos** | `tuto-` | Un cas concret, de bout en bout : du capteur jusqu'à vos données, chaque écran expliqué champ par champ. |
| **Descriptions** | `description-` | Comment la box fonctionne, pour choisir la bonne installation. |
| **SAV** | `sav-` | Un symptôme, son diagnostic et sa solution. |

## Référence de l'API (en anglais)

[API reference](en/api-reference.md) : tout ce qu'un programme, un script ou une IA
peut faire avec la box. Trouver la box, déclarer un capteur à partir de son étiquette
ou de son QR code, choisir un décodeur, brancher une intégration, envoyer une commande,
sauvegarder, mettre à jour. API HTTP, flux USB, MQTT, Home Assistant, ThingsBoard.

## Tutos

| Tuto | Ce que vous obtenez à la fin |
|---|---|
| [Recevoir les mesures d'un capteur Dragino sur votre broker MQTT](fr/tuto-dragino-vers-broker-mqtt.md) | Un Dragino déclaré sur le serveur intégré de la box, ses mesures décodées publiées sur votre broker MQTT. |
| [Récupérer les mesures de vos capteurs sur TTN](fr/tuto-recuperer-mes-donnees-sur-ttn.md) | La box déclarée comme passerelle TTN, un Dragino LHT52 enregistré sur TTN, ses mesures lues sur le serveur MQTT de TTN. |
| [Installer la box sur un site sans Internet, avec un routeur 4G](fr/tuto-site-isole-en-4g.md) | Une box en 4G avec 5 capteurs, ses mesures sur FurgoSuperviseur ou ThingsBoard, et environ 16 Mo de données par mois. |

## Descriptions

| Description | La question à laquelle elle répond |
|---|---|
| [Serveur LoRaWAN intégré ou serveur externe : lequel choisir ?](fr/description-serveur-integre-ou-externe.md) | Qui détient les clés de vos capteurs, ce qui sort de la box, combien de données, ce qui se passe quand Internet tombe, et quatre installations types. |

## SAV

| Fiche SAV | Le symptôme |
|---|---|
| [Mon capteur ne remonte pas](fr/sav-capteur-ne-remonte-pas.md) | Un capteur déclaré sur le serveur intégré ne donne rien : sept cas, du capteur muet à l'intégration en échec, avec l'enquête dans la page `/lns`. |
