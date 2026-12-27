"""What the test voices say: spoken requests in English, Spanish and
Portuguese, mixed with names of programs.

LINES: (id, language, what is said, the words that must come out, how a voice
of that language has to spell it to sound like a person). A must-word is a
choice of spellings split by "|"; they must come in this order. A request is
"understood" when they all came out: a wrong "the" does no harm, a wrong name,
number, "no" or verb does.
"""

LINES = [
    ("en01", "en", "Open Firefox.", "open,firefox|fire fox", None),
    ("en02", "en", "Open Spotify and play something calm.",
     "open,spotify,play", None),
    ("en03", "en", "Switch to Discord.", "switch,discord", None),
    ("en04", "en", "Go to settings and turn on the dark theme.",
     "settings,turn on,dark", None),
    ("en05", "en", "Click on save.", "click,save", None),
    ("en06", "en", "Close this window.", "close,this,window", None),
    ("en07", "en", "Move this file over there.", "move,this,there", None),
    ("en08", "en", "Archive the three messages from Nordwind and delete the "
     "one from Lucky Prize.", "archive,three|3,nordwind|nord wind|north wind"
     ",delete,lucky prize", None),
    ("en09", "en", "Click the blue button, no, the other one.",
     "click,blue,no,other", None),
    ("en10", "en", "Open the, uh, open the file manager.",
     "open,file manager", None),
    ("en11", "en", "Set the language to Portuguese and save.",
     "language,portuguese,save", None),
    ("en12", "en", "Search for cheap flights to Lisbon in Brave.",
     "search,flights,lisbon,brave", None),
    ("en13", "en", "Scroll down a bit and open the second link.",
     "scroll down,second|2nd,link", None),
    ("en14", "en", "Open OBS Studio and start recording.",
     "open,obs studio|o b s studio,start,recording", None),
    ("en15", "en", "Write to Marta that I will be ten minutes late.",
     "write,marta|martha,ten|10,late", None),
    ("en16", "en", "Copy this and paste it there.", "copy,this,paste,there",
     None),
    ("en17", "en", "Don't delete anything, just show me the old files.",
     "don't|do not|dont,delete,show,old files", None),
    ("en18", "en", "Open GIMP and crop this picture to a square.",
     "open,gimp,crop,square", None),
    ("en19", "en", "Set the volume to thirty percent.",
     "volume,thirty|30", None),
    ("en20", "en", "Turn off the sounds, I mean the notifications.",
     "turn off,sounds,notifications", None),

    ("es01", "es", "Abre Firefox.", "abre,firefox|fire fox",
     "Abre Fáierfox."),
    ("es02", "es", "Abre Spotify y pon algo tranquilo.",
     "abre,spotify,pon,tranquilo", "Abre Espótifai y pon algo tranquilo."),
    ("es03", "es", "Cambia a Discord.", "cambia,discord",
     "Cambia a Díscord."),
    ("es04", "es", "Ve a ajustes y activa el tema oscuro.",
     "ajustes,activa,oscuro", None),
    ("es05", "es", "Haz clic en guardar.", "clic|click,guardar", None),
    ("es06", "es", "Cierra esta ventana.", "cierra,esta,ventana", None),
    ("es07", "es", "Mueve este archivo allí.", "mueve,este,archivo,alli",
     None),
    ("es08", "es", "Archiva los tres mensajes de Nordwind y borra el de "
     "Lucky Prize.", "archiva,tres|3,nordwind|nord wind|north wind,borra,"
     "lucky prize", "Archiva los tres mensajes de Nórduind y borra el de "
     "Laqui Práis."),
    ("es09", "es", "Pulsa el botón azul, no, el otro.",
     "pulsa,azul,no,otro", None),
    ("es10", "es", "Abre el, eh, abre el gestor de archivos.",
     "abre,gestor de archivos", None),
    ("es11", "es", "Pon el idioma en portugués y guarda.",
     "idioma,portugues,guarda", None),
    ("es12", "es", "Busca vuelos baratos a Lisboa en Brave.",
     "busca,vuelos,lisboa,brave", "Busca vuelos baratos a Lisboa en Breiv."),
    ("es13", "es", "Baja un poco y abre el segundo enlace.",
     "baja,segundo|2,enlace", None),
    ("es14", "es", "Abre OBS Studio y empieza a grabar.",
     "abre,obs studio|obs estudio|o b s studio|obese studio,grabar",
     "Abre o be ese estudio y empieza a grabar."),
    ("es15", "es", "Escribe a Marta que llegaré diez minutos tarde.",
     "escribe,marta,diez|10,tarde", None),
    ("es16", "es", "Copia esto y pégalo ahí.", "copia,esto,pegalo,ahi",
     None),
    ("es17", "es", "No borres nada, solo enséñame los archivos viejos.",
     "no,borres,ensename,archivos viejos", None),
    ("es18", "es", "Abre GIMP y recorta esta foto en cuadrado.",
     "abre,gimp,recorta,cuadrado", "Abre Guimp y recorta esta foto en "
     "cuadrado."),
    ("es19", "es", "Pon el volumen al treinta por ciento.",
     "volumen,treinta|30", None),
    ("es20", "es", "Quita los sonidos, digo, las notificaciones.",
     "quita,sonidos,notificaciones", None),
    ("es21", "es", "Haz scroll hasta abajo y dale a download.",
     "scroll,abajo,download", "Haz escrol hasta abajo y dale a dáunloud."),
    ("es22", "es", "Entra en settings y pon el dark mode.",
     "settings,dark mode", "Entra en sétins y pon el darc moud."),

    ("pt01", "pt", "Abre o Firefox.", "abre|abra,firefox|fire fox",
     "Abre o Fáierfox."),
    ("pt02", "pt", "Abre o Spotify e toca alguma coisa calma.",
     "abre|abra,spotify,toca", "Abre o Ispótifai e toca alguma coisa "
     "calma."),
    ("pt03", "pt", "Muda para o Discord.", "muda,discord",
     "Muda para o Díscord."),
    ("pt04", "pt", "Vai às configurações e liga o tema escuro.",
     "configuracoes,liga,escuro", None),
    ("pt05", "pt", "Clica em salvar.", "clica|clique,salvar", None),
    ("pt06", "pt", "Fecha esta janela.", "fecha|feche,esta|essa,janela",
     None),
    ("pt07", "pt", "Move este arquivo para ali.",
     "move|mova,este|esse,arquivo,ali", None),
    ("pt08", "pt", "Arquiva as três mensagens da Nordwind e apaga a da Lucky "
     "Prize.", "arquiva,tres|3,nordwind|nord wind|north wind,apaga,"
     "lucky prize", "Arquiva as três mensagens da Nórduind e apaga a da Lâqui "
     "Práis."),
    ("pt09", "pt", "Clica no botão azul, não, no outro.",
     "clica|clique,azul,nao,outro", None),
    ("pt10", "pt", "Abre o, hã, abre o gestor de arquivos.",
     "abre|abra,gestor de arquivos", None),
    ("pt11", "pt", "Põe o idioma em espanhol e guarda.",
     "idioma,espanhol,guarda", None),
    ("pt12", "pt", "Procura voos baratos para Lisboa no Brave.",
     "procura,voos,lisboa,brave", "Procura voos baratos para Lisboa no "
     "Brêiv."),
    ("pt13", "pt", "Desce um pouco e abre o segundo link.",
     "desce,segundo|2,link", None),
    ("pt14", "pt", "Abre o OBS Studio e começa a gravar.",
     "abre|abra,obs studio|obs estudio|o b s studio,gravar",
     "Abre o ó bê ésse istúdio e começa a gravar."),
    ("pt15", "pt", "Escreve à Marta que vou chegar dez minutos atrasado.",
     "escreve|escreva,marta,dez|10,atrasado", None),
    ("pt16", "pt", "Copia isto e cola aí.", "copia|copie,isto|isso,cola,ai",
     None),
    ("pt17", "pt", "Não apagues nada, só me mostra os arquivos antigos.",
     "nao,apagues|apague|apagues,mostra|mostre,arquivos antigos", None),
    ("pt18", "pt", "Abre o GIMP e corta esta foto em quadrado.",
     "abre|abra,gimp,corta,quadrado", "Abre o Guimp e corta esta foto em "
     "quadrado."),
    ("pt19", "pt", "Põe o volume em trinta por cento.",
     "volume,trinta|30", None),
    ("pt20", "pt", "Desliga os sons, quer dizer, as notificações.",
     "desliga|desligue,sons,notificacoes", None),
    ("pt21", "pt", "Faz scroll até o fim e clica em download.",
     "scroll,fim,download", "Faz iscrôl até o fim e clica em dáunloud."),
    ("pt22", "pt", "Entra em settings e põe o dark mode.",
     "settings,dark mode", "Entra em sétins e põe o darc môud."),
]

# names said after "Open": the name, how a Spanish and a Brazilian voice
# spell it to sound as people there say it (None: as written)
NAMES = [
    ("Firefox", "Fáierfox", "Fáierfox"),
    ("Brave", "Breiv", "Brêiv"),
    ("Chrome", "Croum", "Crôum"),
    ("Spotify", "Espótifai", "Ispótifai"),
    ("Steam", "Estim", "Istím"),
    ("Discord", "Díscord", "Díscord"),
    ("Telegram", "Télegram", "Télegram"),
    ("WhatsApp", "Guatsap", "Uátisap"),
    ("GIMP", "Guimp", "Guimp"),
    ("Inkscape", "Inkskeip", "Inkskêip"),
    ("Blender", "Blénder", "Blênder"),
    ("LibreOffice", "Libre ófis", "Libre ófice"),
    ("OBS Studio", "o be ese estudio", "ó bê ésse istúdio"),
    ("VLC", "uve ele ce", "vê éle cê"),
    ("Audacity", "Audásiti", "Audáciti"),
    ("Krita", "Crita", "Crita"),
    ("Kdenlive", "Ka den laiv", "Cá den láiv"),
    ("Dolphin", "Dolfin", "Dólfin"),
    ("Konsole", "Cónsol", "Cônsoul"),
    ("Obsidian", "Obsidian", "Obsídian"),
    ("Thunderbird", "Zánderberd", "Tânderbârd"),
    ("Visual Studio Code", "Vísual estudio coud", "Vísual istúdio côud"),
    ("Lutris", "Lutris", "Lutris"),
    ("qBittorrent", "Cu bitórrent", "Quiú bitórrent"),
    ("Minecraft", "Máincraft", "Máincráft"),
    ("Roblox Studio", "Róblox estudio", "Róblox istúdio"),
    ("Signal", "Sígnal", "Sígnal"),
    ("Slack", "Eslac", "Islék"),
    ("Zoom", "Zum", "Zum"),
    ("Flatseal", "Flat sil", "Flét sil"),
]
OPEN = {"en": "Open {}.", "es": "Abre {}.", "pt": "Abre o {}."}

# for the other tests: while the first word is said the pointer is at the
# first colour, then it goes to the second
POINT = [("Move this over there.", "en", "red", "blue"),
         ("Copia esto y pégalo ahí.", "es", "green", "yellow"),
         ("Move isto para ali.", "pt", "blue", "green"),
         ("Copy this and put it here.", "en", "yellow", "red"),
         ("Mueve este archivo allí.", "es", "blue", "red"),
         ("Copia isto e cola aqui.", "pt", "red", "green")]

MORE = [("count", "en", "One, two, three, four, five."),
        ("no", "en", "No, I mean English.")] + [
    ("this%d" % k, lang, text) for k, (text, lang, _, _) in enumerate(POINT)]
