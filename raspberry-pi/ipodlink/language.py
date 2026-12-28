# SPDX-License-Identifier: GPL-3.0-only
"""The words the Raspberry Pi puts on the iPod's screen, in the language the
iPod names in its hello. A `Text` is this program's own; names from a library
are plain strings and stay as they are."""


class Text(str):
    """`Text("%s Songs", 12)`: reads as English, remembers how it was made."""

    def __new__(cls, template, *arguments):
        made = super().__new__(cls, template % arguments if arguments else template)
        made.template, made.arguments, made.parts = template, arguments, None
        return made

    @classmethod
    def joined(cls, *parts):
        """The parts that say something, with commas between."""
        parts = [p for p in parts if p]
        made = cls(", ".join(parts))
        made.parts = parts
        return made


DUTCH = {
    "Add Server": "Voeg server toe", "Add a Server": "Voeg een server toe", "Not Signed In": "Niet ingelogd", "Albums": "Albums", "Artists": "Artiesten",
    "Connected": "Verbonden", "Enter an address": "Voer een adres in", "Favourites": "Favorieten",
    "Found nearby, select to pair": "Gevonden, kies om te koppelen", "Home": "Start",
    "Liked Songs": "Nummers die je leuk vindt", "Most Played": "Vaakst gespeeld",
    "Not Available": "Niet beschikbaar", "Remove Server": "Verwijder server", "Offline": "Offline", "Play on iPod": "Speel op iPod",
    "Playlists": "Afspeellijsten", "Recently Added": "Onlangs toegevoegd",
    "Recently Played": "Onlangs gespeeld", "Search": "Zoek", "Servers": "Servers",
    "Sign In": "Log in", "Sign Out": "Log uit", "Sign-in failed": "Inloggen mislukt", "Songs": "Nummers",
    "Something Different": "Iets anders", "Top Artists": "Topartiesten", "Top Songs": "Topnummers",
    "Up Next": "Volgende", "Your Library": "Je bibliotheek", "%s Songs": "%s nummers",
    "1 Song": "1 nummer", "%s Albums": "%s albums", "1 Album": "1 album",
    "All Songs": "Alle nummers", "All Albums": "Alle albums",
    "Use your phone's camera": "Gebruik je telefooncamera",
    "Get Spotify's Player": "Haal Spotify-speler op", "From Spotify, on its terms": "Van Spotify, met diens voorwaarden",
    "Now choose Play on iPod.": "Kies nu Speel op iPod.",
    "Spotify has no player for this Raspberry Pi.": "Spotify heeft geen speler voor deze Raspberry Pi.",
    "Spotify's player does not run here.": "De speler van Spotify werkt hier niet.",
    "Spotify's player could not be downloaded.": "De speler van Spotify kon niet worden gedownload.",
    "Choose Get Spotify's Player in the Spotify menu first.": "Kies eerst Haal Spotify-speler op in het Spotify-menu.",
    "Spotify's player is too old. Choose Get Spotify's Player in the Spotify menu.":
        "De speler van Spotify is te oud. Kies Haal Spotify-speler op in het Spotify-menu.",
    "Set up with your phone": "Stel in met je telefoon",
    "Choose iPod in Spotify": "Kies iPod in Spotify", "Play On": "Speel op",
    "This iPod": "Deze iPod", "Selected": "Gekozen", "Settings": "Instellingen",
    "Sort": "Sorteer", "Sort By": "Sorteer op", "Order": "Volgorde", "Title": "Titel", "Artist": "Artiest",
    "Album": "Album", "Date Added": "Toegevoegd", "Year": "Jaar", "Automatic": "Automatisch",
    "Playlist Order": "Lijstvolgorde", "Normal": "Normaal", "Reversed": "Omgekeerd",
    "Newest First": "Nieuwste eerst", "Oldest First": "Oudste eerst", "A to Z": "A tot Z", "Z to A": "Z tot A",
    "Downloads": "Downloads", "Downloading %s of %s": "Downloadt %s van %s", "Downloading %s.": "%s wordt gedownload.",
    "Downloading 1 song.": "1 nummer wordt gedownload.", "Downloading %s songs.": "%s nummers worden gedownload.",
    "%s could not be downloaded.": "%s kon niet worden gedownload.", "Remove Downloads": "Verwijder downloads",
    "There are no songs in it.": "Er staan geen nummers in.",
    "The Raspberry Pi has no room for more songs.": "De Raspberry Pi heeft geen ruimte voor meer nummers.",
    "On": "Aan", "Off": "Uit", "Original": "Origineel", "Quiet": "Zacht", "Loud": "Luid", "Standard": "Standaard",
    "Best": "Beste", "Bluetooth Quality": "Bluetooth-kwaliteit", "Artwork in Lists": "Hoezen in lijsten",
    "Streaming Quality": "Streamkwaliteit", "In the Spotify app: the list of devices, iPod, then the quality. The next song has it.":
        "In de Spotify-app: de lijst met apparaten, iPod, dan de kwaliteit. Het volgende nummer heeft die.",
    "Volume Level": "Volumeniveau", "Sound Quality": "Geluidskwaliteit", "Sign In Again": "Log opnieuw in",
    "To like songs": "Om nummers te liken", "Add to Playlist": "Voeg toe aan lijst", "Added to %s.": "Toegevoegd aan %s.",
    "Choose Sign In Again in the Settings of Spotify.": "Kies Log opnieuw in bij Instellingen van Spotify.",
    "%s is gone. Choose another under Play On.": "%s is weg. Kies een ander onder Speel op.",
    "Open Spotify on your phone, start a song and choose the device iPod. No iPod there? "
    "Scan this and give the key again.":
        "Open Spotify op je telefoon, start een nummer en kies het apparaat iPod. Staat iPod er niet? "
        "Scan dit en geef de sleutel opnieuw.",
    "Choose Play on iPod in the Spotify menu first.": "Kies eerst Speel op iPod in het Spotify-menu.",
    "Open Spotify on your phone, start a song and choose the device iPod. Once is enough.":
        "Open Spotify op je telefoon, start een nummer en kies het apparaat iPod. Een keer is genoeg.",
    "You are signed out of Spotify.": "Je bent uitgelogd bij Spotify.",
    "Scan this with your phone's camera, on the same Wi-Fi. Your phone warns about the certificate: "
    "it is this iPod's own.": "Scan dit met de camera van je telefoon, op dezelfde wifi. Je telefoon "
                              "waarschuwt voor het certificaat: dat is van deze iPod.",
    "Nothing found for %s.": "Niets gevonden voor %s.",
    "%s could not be played.": "%s kon niet worden gespeeld.",
    "A Wi-Fi password has 8 to 63 characters.": "Een wifi-wachtwoord heeft 8 tot 63 tekens.",
    "Bluetooth is off.": "Bluetooth staat uit.",
    "Check the password and try again.": "Controleer het wachtwoord en probeer opnieuw.",
    "Check the user name and password.": "Controleer de gebruikersnaam en het wachtwoord.",
    "Choose a server first.": "Kies eerst een server.",
    "Folders have no search.": "In mappen kun je niet zoeken.",
    "Mornye does not answer there.": "Mornye antwoordt daar niet.",
    "No Mornye answers at %s. Is Mornye open there, with sharing on?":
        "Geen Mornye op %s. Staat Mornye daar open, met delen aan?",
    "Nobody answered at the computer.": "Niemand antwoordde bij de computer.",
    "The computer did not allow this iPod.": "De computer liet deze iPod niet toe.",
    "This account may not use your Spotify app. Add it under User Management.":
        "Dit account mag je Spotify-app niet gebruiken. Voeg het toe bij User Management.",
    "No Spotify player is active.": "Er is geen Spotify-speler actief.",
    "No headphones are connected.": "Er is geen koptelefoon verbonden.",
    "No music server answers there.": "Daar antwoordt geen muziekserver.",
    "Nothing is playing.": "Er speelt niets.",
    "Open Spotify and choose Sign In.": "Open Spotify en kies Log in.",
    "Open pairing in Mornye on the computer first.": "Open eerst koppelen in Mornye op de computer.",
    "Pairing was refused.": "Het koppelen is geweigerd.",
    "Scan for networks again.": "Zoek opnieuw naar netwerken.",
    "Soloist did not take the key.": "Soloist nam de sleutel niet aan.",
    "Soloist is not running.": "Soloist draait niet.",
    "Spotify Premium is needed for this.": "Hiervoor is Spotify Premium nodig.",
    "Spotify asks to wait a moment.": "Spotify vraagt even te wachten.",
    "Spotify asks you to sign in again.": "Spotify vraagt je opnieuw in te loggen.",
    "Spotify did not answer as expected.": "Spotify antwoordde anders dan verwacht.",
    "Spotify has it no longer.": "Spotify heeft dit niet meer.",
    "Spotify refused the sign-in.": "Spotify weigerde het inloggen.",
    "Spotify's limit for personal apps is reached. Try again in %s hours.":
        "De Spotify-limiet voor eigen apps is bereikt. Probeer het over %s uur opnieuw.",
    "Spotify's limit for personal apps is reached. Try again in %s minutes.":
        "De Spotify-limiet voor eigen apps is bereikt. Probeer het over %s minuten opnieuw.",
    "The Bluetooth radio is blocked.": "De Bluetooth-radio is geblokkeerd.",
    "The PIN has six digits.": "De pincode heeft zes cijfers.",
    "The PIN is not right.": "De pincode klopt niet.",
    "The address is not complete.": "Het adres is niet volledig.",
    "The computer could not prove itself.": "De computer kon zich niet bewijzen.",
    "The computer gave no key.": "De computer gaf geen sleutel.",
    "The computer is out of reach.": "De computer is buiten bereik.",
    "The computer refused to pair.": "De computer weigerde te koppelen.",
    "The computer's answer makes no sense.": "Het antwoord van de computer klopt niet.",
    "The computer's certificate does not match.": "Het certificaat van de computer klopt niet.",
    "The connection was refused.": "De verbinding is geweigerd.",
    "The device did not answer.": "Het apparaat antwoordde niet.",
    "The device did not answer. Is it on?": "Het apparaat antwoordde niet. Staat het aan?",
    "The device did not connect.": "Het apparaat maakte geen verbinding.",
    "The device is out of reach.": "Het apparaat is buiten bereik.",
    "The device offers nothing the iPod can use.": "Het apparaat biedt niets wat de iPod kan gebruiken.",
    "The list has changed.": "De lijst is veranderd.",
    "The network did not answer.": "Het netwerk antwoordde niet.",
    "The network gave no address.": "Het netwerk gaf geen adres.",
    "The network is out of reach.": "Het netwerk is buiten bereik.",
    "The server did not answer.": "De server antwoordde niet.",
    "The server is out of reach.": "De server is buiten bereik.",
    "The server's certificate changed. Pair it again.":
        "Het certificaat van de server is veranderd. Koppel opnieuw.",
    "The server's certificate is not trusted.": "Het certificaat van de server is niet te vertrouwen.",
    "There is no WebDAV folder at that address.": "Op dat adres is geen WebDAV-map.",
    "There is no such share or folder.": "Die gedeelde map bestaat niet.",
    "This Raspberry Pi has no Bluetooth.": "Deze Raspberry Pi heeft geen Bluetooth.",
    "This Raspberry Pi has no Wi-Fi.": "Deze Raspberry Pi heeft geen wifi.",
    "Too many attempts. Wait a moment.": "Te veel pogingen. Wacht even.",
    "Update Mornye on the computer.": "Werk Mornye op de computer bij.",
    "Wi-Fi is off.": "Wifi staat uit.",
    "Phone": "Telefoon", "Contacts": "Contacten", "Recents": "Recent", "No Phone": "Geen telefoon",
    "Allow Contacts": "Sta contacten toe", "Unknown": "Onbekend", "Missed": "Gemist", "Outgoing": "Uitgaand",
    "Incoming": "Inkomend", "mobile": "mobiel", "work": "werk", "home": "thuis", "phone": "telefoon",
    "Settings, Bluetooth, the (i) beside this iPod: turn on Sync Contacts.":
        "Instellingen, Bluetooth, de (i) bij deze iPod: zet Synchroniseer contacten aan.",
    "No phone is connected.": "Er is geen telefoon verbonden.",
    "Connect headphones with a microphone to talk.": "Verbind een koptelefoon met microfoon om te praten.",
    "The call could not be answered.": "Het gesprek kon niet worden aangenomen.",
    "The call could not be ended.": "Het gesprek kon niet worden beëindigd.",
    "The phone did not dial.": "De telefoon belde niet.",
    "Siri is turned off on the phone.": "Siri staat uit op de telefoon.",
    "Write the address as smb://server/share.": "Schrijf het adres als smb://server/map.",
}
LANGUAGES = {"nl": DUTCH}


class Speaker:
    """Says a Text in the iPod's language, and English where it has no word."""

    def __init__(self, locale=""):
        self.words = LANGUAGES.get(locale[:2].lower(), {})

    def say(self, text):
        if not self.words or not isinstance(text, Text):
            return text
        if text.parts:
            return ", ".join(map(self.say, text.parts))
        said = self.words.get(text.template, text.template)
        return said % text.arguments if text.arguments else said
