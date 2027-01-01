# Co je nového v Hlídači

Číslo verze je jen pro přehled. Aktualizace se řídí ověřenou větví `stabilni` na GitHubu.
Nejnovější verze je nahoře.

## 1.49.0 – 1. 1. 2027

- **Hub dostane počasí po dnech:** tlak, nejnižší a nejvyšší teplotu a nejsilnější poryv z vlastní stanice. Hub z toho
  na PC skládá stránku „Počasí a pohoda“. Hlídač sám se nijak jinak nemění.

## 1.48.0 – 1. 1. 2027

- **Tiché selhání se ohlásí:** když se celá domácnost šest hodin neptá Hlídače na DNS, ačkoli se v tu dobu
  obvykle ptá (aspoň v 5 ze 7 předchozích dnů), přijde jedno upozornění „Domácnost se neptá na DNS“. Zůstává v hlavním
  přehledu, dokud se domácnost zase neptá. Jediné ptající se zařízení ticho zakryje. Zařízení, která obcházejí DNS,
  hlásí dál jako dřív.
- **Hlavní stránka hlásí, co se rozbilo:** když se nedaří posílat upozornění na Telegram nebo ntfy, když poslední
  záloha selhala, když je předpověď počasí stará (nebo se nestáhla), nebo když se router třikrát za sebou nepřečte (předpověď se v době výpadku internetu neřeší).
  Chyba odesílání zmizí až po první úspěšně odeslané zprávě. Vypnutá funkce se nehlásí.
- **Noční výhled v denním souhrnu** (nové nastavení na stránce Upozornění, výchozí vypnuté): denní souhrn přidá
  nejnižší noční teplotu, srážky, vítr a to, jestli ráno může být námraza na autě. Když předpověď chybí nebo je stará,
  napíše to.

## 1.47.0 – 31. 12. 2026

- **Předpověď pro Hub:** Hub na herním PC teď dostane i hodinová měření tvé stanice za 72 hodin a předpověď na tři dny (opravenou podle tvé stanice, až bude
  mít dost dat) a může ji popsat slovy. Upozornění na mráz a počasí dál posílá Hlídač sám.

## 1.46.2 – 31. 12. 2026

- **Zpevnění zabezpečení:** příliš velký požadavek na přihlašovací stránku se odmítne dřív, než se uloží na kartu;
  limit chybných pokusů nejde obejít podvrženou hlavičkou; `sudo hlidac-vratit` nenačítá soubory z aktuální složky.
- Zrušená stránka `/api/docs`, která načítala skripty z cizího serveru. Popis rozhraní zůstává na `/openapi.json`.

## 1.46.1 – 31. 12. 2026

- **Méně zápisů na SD kartu:** Hlídač drží databázi otevřenou a DNS dotazy ukládá jednou za minutu místo
  každých 15 sekund. Nové dotazy se proto ukážou až do minuty a při výpadku proudu může chybět poslední
  minuta až dvě.

## 1.46.0 – 31. 12. 2026

- Záloha na PC: herní PC si může samo stahovat šifrovanou zálohu Hlídače (po zapnutí a jednou denně,
  drží jich 8). Zapneš ji na stránce Zálohy. Potvrzené uložení se počítá jako záloha mimo kartu.

## 1.45.0 – 31. 12. 2026

- **Grafy herního PC:** na stránce Čidla má PC čtyři samostatné grafy (teploty, ventilátory, vytížení, příkon) místo jednoho nečitelného a hodnoty mají české názvy s jednotkami. Naměřená data se nemění.

## 1.44.0 – 30. 12. 2026

- **DNS po hodinách:** na stránce Stav v části „Proč je DNS pomalé“ je nová rozbalovací tabulka. Pro každou hodinu z posledních 24 ukazuje počet dotazů, medián, 95 % a kolik dotazů zůstalo bez odpovědi. Je z ní vidět, jestli DNS zpomaluje jen v některou dobu (třeba večer), nebo pořád. Naplní se při nejbližším hodinovém přepočtu.

## 1.43.8 – 27. 12. 2026

- **Zmeškaná kopie zálohy se dožene:** když v době denní zálohy nebyl cíl kopie dostupný (vypnuté PC, vytažená flashka), Hlídač to nově zkouší každou hodinu znovu a nejnovější zálohu zkopíruje, jakmile to jde. Do té doby Stav systému ukazuje chybu kopie.

## 1.43.7 – 25. 12. 2026

- **Přihlášení k routeru MR600 s novým firmwarem, druhý pokus:** po 1.43.6 router klíč přijal, ale odmítl samotné přihlášení (chyba 71234), protože nový firmware šifruje i přihlášení a další požadavky jinak (AES-GCM, podpis na křivce P-256). Hlídač to nově dělá stejně jako webová stránka routeru. Starší firmware funguje dál beze změny. Čtení údajů po přihlášení je zatím odhad podle staršího postupu: jestli to na tvém routeru projde, ukážou až logy. Internet a DNS to neovlivňuje.

## 1.43.6 – 25. 12. 2026

- **Přihlášení k routeru Archer MR600 s novým firmwarem:** po aktualizaci firmwaru se Hlídač k routeru nemohl přihlásit (chyba „Unknown error ecc_key!“), takže přestalo fungovat čtení signálu LTE, seznam zařízení z routeru, SMS a záloha nastavení routeru. Nový firmware používá jinou šifrovací křivku (P-256). Hlídač ji nově pozná sám; starší firmware (P-224) funguje dál. Internet a DNS to nikdy neovlivnilo. Jestli se přihlášení po aktualizaci opravdu povede, se ukáže až na tvém routeru.

## 1.43.5 – 25. 12. 2026

- **Graf meteostanice je přehlednější:** místo jednoho grafu s osmi čarami jsou čtyři pod sebou – teplota a vlhkost, vítr a nárazy, srážky, sluneční záření a UV. Každý má vlastní osu od nuly. Čidla bez těchto veličin (váha úlu, teploty) mají graf jako dřív.

## 1.43.4 – 24. 12. 2026

- **Graf čidel (i meteostanice) ukazuje posledních 24 hodin** ať je přehledný (dřív to bylo sedm dní). Nad grafem se dá přepnout na 24 hodin, 48 hodin nebo 7 dní. Starší hodnoty se dál ukládají a jdou stáhnout do Excelu (CSV pod grafem).

## 1.43.3 – 24. 12. 2026

- **Po aktualizaci routeru zmizí hláška o staré verzi firmwaru:** stránka Router i kontrola firmwaru teď berou nainstalovanou verzi z posledního čtení routeru (jednou za hodinu), ne ze včerejší kontroly. Po změně verze v routeru se stav porovná hned, ne až za den.

## 1.43.2 – 23. 12. 2026

- **Menu je kratší:** z levého panelu zmizely „LTE, nebo Starlink?“ a „Co je nového“. Porovnání se Starlinkem najdeš odkazem na stránce Připojení, změny verzí přes číslo verze nahoře a odkaz na stránce Aktualizace. Obě stránky jsou i na stránce „Kde co najdu“ a staré adresy fungují dál.
- Na telefonu mají skupiny menu zase nadpisy, takže se v menu snáz orientuješ.

## 1.43.1 – 23. 12. 2026

- **Hlavní stránka:** nahoře je nejvýš 3 věci k vyřešení, zbytek je sbalený pod „Další věci k vyřešení“. Přibyl panel **Dnes doma**: venkovní teplota, nejnižší předpovídaná teplota v noci (s varováním před mrazem), co lze právě sázet a kdy je o víkendu vhodné okno na prohlídku včel (jen když máš zapnutá upozornění na zahradu).
- Na hlavní stránce se teď ukáže i mlčící čidlo nebo slabá baterie čidla a záloha starší než týden.

## 1.43.0 – 23. 12. 2026

- **Trvalý denní archiv.** Podrobná data se po čase mažou (čidla po 400 dnech, měření LTE po 2 letech) a smazané se už nedají dopočítat. Hlídač proto každý den zapíše do databáze pár čísel (nejmenší, prostřední a největší hodnota) pro čidla a váhy, signál a odezvu LTE, spotřebu dat a výpadky proudu. Tahle čísla se nemažou, takže půjde srovnávat sezóny i po letech. Nic se kvůli tomu nemění na stránkách; archiv se začne plnit sám a zapíše i dosud uložené dny.
- U upozornění přibyla tlačítka **Užitečné** a **Planý poplach**. Hlídač si trvale zapamatuje součet reakcí podle typu upozornění, aby šlo později doladit, co se posílá.
- Když odebereš čidlo i s daty, smaže se i jeho archiv.
- **Varování před mrazem** (jen když máš na stránce Počasí zapnuté upozornění na zahradu, od března do listopadu). Odpoledne a večer Hlídač napíše, že v noci hrozí mráz nebo přízemní mrazík (předpověď do 2 °C, protože u země bývá chladněji). V noci navíc hlídá skutečnou teplotu z tvé meteostanice (do 1 °C) a pošle upozornění i během nočního klidu. Jednou za noc.

## 1.42.0 – 23. 12. 2026

- Přehled už netvrdí „Internet funguje“, když se internet právě neměří. Napíše, že se neměří, a nabídne odkaz na zapnutí.
- Před odebráním čidla, zrušením kalibrace a smazáním bodu na mapě Wi-Fi se Hlídač zeptá, jestli to opravdu chceš.
- Na telefonu už stránky Zařízení a Domény nepřetékají do strany (tabulky se dají posouvat) a dvousloupcové části se vejdou na úzký displej. Malá tlačítka jsou na telefonu větší.
- Tlačítko Menu se už nezobrazuje na notebooku, kde je menu vlevo.
- Pole pro hesla a deník zahrady mají popisky pro čtečky obrazovky.
- Když se nenačte graf, Hlídač to napíše, místo aby zůstalo prázdné místo.

## 1.41.1 – 23. 12. 2026

- Opraveny zastaralé texty u aktualizace: repozitář je od 13. 12. veřejný (hláška bez tokenu už netvrdí, že je soukromý). Tlačítko Aktualizace zatím token GitHubu pořád vyžaduje; nepovinný bude v jedné z dalších verzí.
- Dokumentace: svařovaný rám z jeklu je rozhodnutá podložka pod úl (README u výkresů, postup montáže).

## 1.41.0 – 23. 12. 2026

- Nová: sezónu a prahy plodin (teplota půdy, noční minimum) si upravíš přímo na stránce Počasí, panel Zahrada a včelín → **Upravit prahy plodin**. Uloží se do databáze, takže zůstanou i po aktualizaci a jsou v záloze. Tlačítko Výchozí vrátí původní hodnoty. Ruční úprava souboru `garden.toml` z verze 1.40.1 se nedoporučuje, aktualizace by ji přepsala.

Opravy podle bezpečnostní kontroly z 22. 12. 2026:
- Přihlášení: chybná hesla z cizích adres v síti už nemohou zablokovat přihlášení všem. Jedna adresa se po 5 chybách dál blokuje, při mnoha chybách z různých adres se pokusy jen zpomalí.
- Token Telegramu se nikdy nedostane do logu ani do textu chyby.
- Web posílá bezpečnostní hlavičky (stránku nejde vložit do cizího rámu).
- Firmware včelí váhy: heslo Wi-Fi pro nastavení se losuje při každém spuštění a ukáže se na displeji (dřív pevné „vcelivaha“). Přijímač si čísla zpráv pamatuje i po restartu, takže starou zachycenou zprávu nejde přehrát. Opakované zprávy potvrzuje nejvýš jednou za 2 s. Po uložení nastavení přijímače se čísla zpráv vynulují (třeba po nahrání nového firmwaru do uzlu). **Firmware je potřeba znovu nahrát do obou desek.**

## 1.40.1 – 23. 12. 2026

- Kalendář plodin (sezóny, prahy půdy a nočních minim) je nově v souboru `garden.toml`, takže se dá upravit bez zásahu do kódu. Hodnoty zůstávají stejné a jsou to pořád návrhy, neověřené na zahradě. Když soubor chybí nebo je špatný, použije se původní seznam a zapíše se chyba do logu.

## 1.40.0 – 23. 12. 2026

- Nová: na stránce Počasí v tabulce Dům přibyly **rosný bod** (teplota, na kterou musí vzduch vychladnout, aby se vodní pára srážela) a **VPD** (deficit sytých par, kolik vlhkosti vzduch ještě pojme). Počítají se z teploty a vlhkosti stanice, žádné nové čidlo ani zápis do databáze.

## 1.39.1 – 23. 12. 2026

- Oprava: na kartě meteostanice Ecowitt (Čidla) se nově ukazuje rychlost větru, nárazy a intenzita srážek. Na stránce Počasí přibyl řádek **směr větru** (stupně a světová strana) u údajů z domu.

## 1.39.0 – 22. 12. 2026

- Nová: na stránce Počasí panel **Zahrada a včelín**. Z předpovědi navrhuje víkendová okna pro prohlídku úlů (duben–září, od 15 °C, vítr do 5 m/s, bez deště, bouřky a silných nárazů) a kdy lze vysazovat nebo sít: cibule, bylinky, brambory, řepa, rajčata, papriky, bazalka a okurky. Každá plodina má svou sezónu, práh teploty půdy a nočních minim; počítají se jen úplné noci po výsadbě.
- Teplota půdy se bere z vlastního čidla (veličina `soil_temp_c`), a když žádné není, z předpovědi Open-Meteo v hloubce 6 cm. Stahuje se i vlhkost půdy, zatím jen pro přehled.
- Připomínky: řez jabloní a vinné révy, výsadba česneku.
- Deník zahrady a včelína (prohlídky úlů, výsevy, výsadby, sklizně, řez) přímo na stránce Počasí. Záznamy se jen přidávají.
- Upozornění do mobilu se zapíná zaškrtnutím v panelu (výchozí vypnuto). Chodí nejvýš jednou denně, po ránu a mimo noční klid, a jen s novinkami: změněné okno pro včely, plodina, kterou nově lze vysadit, připomínka jednou za sezónu. Se starou předpovědí se doporučení nepočítají.
- Prahy jsou výchozí návrh a nejsou ověřené na skutečném včelíně ani zahradě. Předpověď platí pro 2 m nad zemí, přízemní mrazík může přijít i při kladné teplotě.

## 1.38.0 – 22. 12. 2026

- Nová: na stránce Počasí panel „Slunce a Měsíc“ – východ a západ slunce dnes i zítra, délka dne, fáze Měsíce s osvětlením a tři příští úplňky. Počítá se přímo v Hlídači z polohy obce, bez internetu.

## 1.37.0 – 22. 12. 2026

- Upozornění na nové domény chodí jednou denně jako souhrn: jedno upozornění na zařízení se seznamem domén. Dřív přišlo upozornění za každou doménu a tvořila skoro 90 % všech upozornění.
- Škodlivé domény se dál hlásí hned a samostatně.
- Nepřečtená upozornění starší 30 dní se sama označí jako přečtená. Při první aktualizaci se jako přečtená označí i dřívější jednotlivá upozornění na nové domény (zůstávají v seznamu).

## 1.36.5 – 21. 12. 2026

- Oprava k 1.36.3: při restartu nebo aktualizaci Hlídače se rozpracovaná dávka DNS událostí zapíše hned a nečeká se do konce 15 s, takže se nic neztratí. Ztráta posledních sekund hrozí už jen při náhlém výpadku proudu.

## 1.36.4 – 21. 12. 2026

- Grafy na stránce Čidla mají nejmenší rozsah osy (vlhkost 10 %, teplota 2 °C, tlak 10 hPa, váha 2 kg). Skok o rozlišení čidla, třeba vlhkost 60 ↔ 61 %, už nevypadá jako velký výkyv. Data se nemění.

## 1.36.3 – 21. 12. 2026

- Zápisy na SD kartu: DNS události se ukládají po dávkách každých 15 sekund místo každou sekundu. Zápisů je výrazně méně, karta se méně opotřebovává. Cena: poslední události (nejvýš 15 s) by se při výpadku proudu ztratily. DNS odpovědi se tím nezdrží.

## 1.36.2 – 21. 12. 2026

- Přehled „Teď“ upozorní, když jsou data ze stanice stará, a kanály WH31 nejsou označené jako „venku“.
- Srážky v hodinových souhrnech: nulová hodnota z vlastního srážkoměru už nepřebije srážky z modelu (nevyhřátý srážkoměr v mrazu ukazuje nulu).
- U srážek je popsané, že stanice udává intenzitu (mm/h) a model úhrn, takže se přímo nesrovnávají.

## 1.36.1 – 21. 12. 2026

- Oprava: přehled „Teď: dům a předpověď“ ukazuje vnitřní čidlo brány a teploměry WH31 (kanály 1–8), ne jen venkovní jednotku WS69.

## 1.36.0 – 21. 12. 2026

- Nová: na stránce Počasí přehled „Teď: dům a předpověď“ – aktuální hodnoty z vlastní stanice vedle modelu Open-Meteo pro obec (teplota, vlhkost, tlak, vítr, nárazy, srážky).

## 1.35.3 – 21. 12. 2026

- Oprava: relativní tlak se už nedoplňuje absolutním tlakem (rozdíl je desítky hPa podle výšky).
- Příjem přijme i formulář, který má jen vnitřní teplotu nebo teploměr na kanálu (WH31), a ne jen venkovní jednotku.
- Na stránce Počasí se ukáže, když venkovní jednotka WS69 nehlásí teplotu a vítr.

## 1.35.2 – 21. 12. 2026

- Oprava: hodina, ze které meteostanice poslala jen některé údaje (třeba jen tlak), už nepřebije předpověď Open-Meteo. Chybějící teplota, srážky a vítr se doplní z Open-Meteo, hodnoty stanice zůstávají přednostní.
- Hodina jen s tlakem se nezapisuje do počasí a nepočítá se jako „den stanice“ při učení předpovědi.

## 1.35.1 – 19. 12. 2026

- **Spolehlivější aktualizace.** Instalační skript při přípravě datové složky měnil vlastníka všech souborů najednou.
  Když zrovna zmizel pomocný soubor databáze (`hlidac.db-shm`, SQLite je za běhu zakládá a ruší), aktualizace
  skončila chybou a Hlídač zůstal na staré verzi. Teď se vlastník mění jen u souborů, které ho mají jiného,
  a zmizelý soubor už aktualizaci nezastaví. Nic se nemění v datech ani v nastavení.

## 1.35.0 – 19. 12. 2026

- **Mapa „Kdy je LTE horší“.** Na stránce *Připojení* přibyla barevná mřížka den v týdnu × hodina za posledních
  30 dní. Zelená znamená, že všechna měření byla v pořádku, žlutá až červená podíl problémových (číslo = procenta),
  šedá hodiny bez měření. Pod mřížkou jsou tři nejhorší hodiny. Když se zhoršení opakuje ve stejnou hodinu, jde
  nejspíš o přetíženou buňku operátora, ne o chybu u vás.

## 1.34.0 – 19. 12. 2026

- **Včelí váhy v týdenním souhrnu.** Pondělní zpráva do mobilu i stránka *Týdenní souhrny* teď ukazují u každého
  úlu poslední váhu a změnu za týden (např. „Úl 1 41,5 kg (+1,2 kg)“) a poznámky z té doby (krmení, vytáčení).
  V krátké zprávě jsou jen změny bez jmen úlů. Bez čidel s váhou se nic nemění.

## 1.33.0 – 19. 12. 2026

- **Výpadky proudu v grafech čidel.** V grafu každého čidla (váha, teploty) je teď šedý pruh s popiskem
  *výpadek proudu* všude tam, kde Hlídač zaznamenal výpadek. Mezera v datech tak není záhadou: hned vidíš,
  že se v té době neměřilo kvůli proudu, a ne kvůli čidlu. Zobrazují se výpadky z posledních 7 dní.

## 1.32.0 – 19. 12. 2026

- **Stažení hodnot čidel do Excelu.** Na stránce *Čidla* je pod grafem každého čidla (třeba včelí váhy) odkaz
  na CSV za 24 hodin, týden, 30 dní nebo rok. Soubor jde otevřít v Excelu: čeština, desetinná čárka, jeden řádek
  na čas a sloupec na každou veličinu (váha, teplota, vlhkost, signál…). Nic se nemění v datech, jen se čtou.

## 1.31.0 – 19. 12. 2026

- **Přístup pro Hub (jen čtení).** V Nastavení přibyl oddíl *Přístup pro Hub*. Vydáš v něm token (chce heslo do
  Hlídače), který se ukáže jen jednou. Hub (lokální AI na herním PC) s ním smí číst souhrny z adres
  `/api/hub/…`: stav, LTE, přenesená data, zařízení, upozornění, čidla (i včelí váhu), počasí a výpadky proudu.
  Dostane jen to, co potřebuje k vyhodnocení: žádný obsah SMS, MAC adresy, poznámky, texty chyb ani nastavení.
- Token funguje jen z domácí sítě (a Tailscale), jen pro čtení a jen pro `/api/hub/`. Volitelně ho jde omezit na
  adresu herního PC. Špatné tokeny se počítají zvlášť, takže Hub nikdy nezablokuje přihlášení do Hlídače.
  Token jde kdykoli zrušit. Hlídač na Hubu nezávisí: bez tokenu se Hubu jen odpovídá chybou 401.
- Po návratu na starší verzi Hub dostane chybu 401; po nové aktualizaci token zase platí (nic se nemusí nastavovat).

## 1.30.0 – 19. 12. 2026

- **Bod v Mapě Wi-Fi jde zadat podle GPS.** Když je jako podklad letecký snímek z ČÚZK, stačí do formuláře vložit
  souřadnice místa z telefonu (třeba z Mapy.cz) a Hlídač bod sám umístí na snímek – bez klepání do mapy. Funguje
  u obou vrstev (Wi-Fi i LoRa). Souřadnice mimo snímek se odmítnou a bod se neuloží.
- Když nahraješ vlastní obrázek místo snímku z ČÚZK, souřadnice snímku se zapomenou (u vlastního obrázku by
  GPS ukazovalo na špatné místo); popisek „Ortofoto © ČÚZK“ pod mapou tam už nezůstane.

## 1.29.0 – 19. 12. 2026

- **Mapa Wi-Fi má druhou vrstvu pro LoRa (868 MHz).** Nahoře na stránce přepneš mezi *Wi-Fi* a *LoRa 868 MHz*.
  LoRa má vlastní stupnici (spolehlivé spojení je od −110 dBm, ne od −75 jako u Wi-Fi), vlastní body a vlastní
  měřidlo – čidlo, které posílá `lora_dbm`. Body Wi-Fi zůstávají beze změny.
- Při návratu na starší verzi Hlídače se body LoRa ukážou mezi body Wi-Fi (starší verze vrstvy nezná).

## 1.28.0 – 19. 12. 2026

- **Graf čidla ukáže i jeho signál.** Čidlo, které zatím posílá jen sílu Wi-Fi, má na stránce Čidla graf
  signálu za poslední týden. U čidel s dalšími veličinami se signál přidá do grafu jen tehdy, když je v datech.

## 1.27.0 – 14. 12. 2026

- **Včelí váha neztratí měření, když vypadne proud doma.** Uzel u úlů čeká na potvrzení od přijímače.
  Neodeslaná měření si drží a pošle je, až přijímač zase běží. Hlídač je zařadí podle času měření.
- Čidlo může poslat, před kolika sekundami se měřilo (pole `age_s`, nejvýš 7 dní). Bez něj se bere čas příjmu, jako dosud.

## 1.26.0 – 14. 12. 2026

- **Výpadek proudu se pozná sám.** Když Raspberry Pi přijde o proud, Hlídač po startu zapíše, kdy výpadek
  začal a skončil, a pošle jedno upozornění „Výpadek proudu“ (i krátký výpadek). Záznamy jsou na stránce Stav systému.
- **Navazující hlášky se nepošlou zvlášť.** Výpadek internetu, čidla nebo webu ve chvíli výpadku proudu
  a 15 minut po něm se připíše k výpadku proudu, nepřijde kvůli němu další upozornění do mobilu. Když
  čidlo nebo web neběží ani potom, ohlásí se normálně.
- Raspberry Pi nemá hodiny s baterií, proto se výpadek zapíše až po seřízení času z internetu
  (po naběhnutí routeru), aby časy od–do seděly.

## 1.25.1 – 14. 12. 2026

- **Záloha databáze doběhne i na pomalé kartě.** Dřív se kopírovala po kouscích a každý nový záznam
  (DNS dotazy chodí pořád) ji vrátil na začátek, takže na SD kartě Raspberry Pi nemusela doběhnout nikdy.
  Teď se databáze zkopíruje najednou; běžný provoz Hlídače při tom nečeká.

## 1.25.0 – 13. 12. 2026

- **Uklizené menu.** Vlevo jsou teď jen stránky, žádné odkazy doprostřed stránky. Skupiny: **Síť** (Zařízení,
  Provoz sítě, Domény, Mapa Wi-Fi), **Internet a router** (Připojení, Router, LTE, nebo Starlink?), **Ochrana**
  (Upozornění, Upozornění do mobilu, Blokování), **Domov** (Počasí, Čidla), **Historie** (Týdenní souhrny,
  Trendy) a **Systém** (Stav systému, Zálohy, Aktualizace, Co je nového, Nastavení, Kde co najdu).
- Kde je, co z menu zmizelo: *Signál a odezva* je stránka **Připojení**; *Výpadky* a *Spotřeba dat* jsou
  oddíly na stránce Připojení; *SMS z routeru* jsou na stránce **Router**; *Mapa srážek* je na stránce **Počasí**;
  *Telemetrie a sledování* je záložka nahoře na stránce **Domény**.
- Stránky Připojení, Počasí, Stav systému, Zařízení, Domény a Provoz sítě mají jednotnou hlavičku: jedna věta,
  pár nejdůležitějších údajů a řádek **Na stránce** s odkazy na jednotlivé oddíly (výpadky, spotřeba dat,
  předpověď, mapa srážek…). Delší vysvětlivky jsou schované pod *Jak to funguje* – stačí rozkliknout.
- Rejstřík **Kde co najdu** a hledání v hlavičce znají i oddíly stránek Připojení a Počasí (např. Proč to drhlo,
  Výhled internetu, Vlastní meteostanice, Hlubší rozbor) a starý název „Signál a odezva“.
- Staré odkazy a záložky fungují dál – adresy stránek ani oddílů se nezměnily. Počty neznámých zařízení
  a nepřečtených upozornění v menu zůstaly.

## 1.24.0 – 13. 12. 2026

- Nová stránka **Zálohy** (v menu ve skupině **Systém**). Je na ní všechno, co bylo v Nastavení pod „Zálohy
  databáze“: Zálohovat teď, seznam záloh a jejich stažení, Ověřit poslední zálohu, kopie záloh na flashku
  a obnova ze zálohy / přenos na jiný počítač. Nahoře je hned vidět, kdy byla poslední záloha, kdy byla záloha
  naposledy mimo kartu, kdy byla naposledy stažená přes web, jak dopadla kopie na flashku a kolik záloh
  je uložených.
- Nová stránka **Aktualizace** (v menu ve skupině **Systém**): kontrola a instalace nové verze, **Vrátit
  předchozí verzi**, token GitHubu a odkazy *Co je nového* a *Zkontrolovat po aktualizaci*. Stránka je schválně
  co nejjednodušší, aby návrat na předchozí verzi fungoval vždycky. Zkušební verze se z webu neaktualizuje
  (jako dřív) – stránka to jen vysvětlí. Kdyby se stránka Aktualizace z jakéhokoli důvodu nedala zobrazit,
  ukáže Hlídač nouzovou stránku, na které jde předchozí verze vrátit dál.
- Oddíl **Stav Hlídače** (verze, DNS, kam přeposílá, zpracované dotazy, sken sítě s tlačítkem *Skenovat teď*,
  databáze, doba učení) je teď nahoře na stránce **Stav systému**. Zálohy jsou tam jedním řádkem s odkazem
  na stránku Zálohy.
- Všechno funguje stejně jako dřív: stažení a obnova zálohy i nastavení kopie chtějí heslo do Hlídače,
  stažená záloha i kopie na flashku jsou šifrované a uložený token GitHubu se nikdy nezobrazuje.
- V Nastavení zůstalo Soukromí, Změna hesla a Databáze výrobců zařízení. Místo přesunutých oddílů je tam odkaz
  „Přesunuto“ a staré záložky a odkazy (např. Nastavení#update nebo Nastavení#backup) se samy přesměrují
  na nové stránky. Hlášky a upozornění teď místo „Nastavení → Zálohy“ píšou „Systém → Zálohy“.

## 1.23.0 – 13. 12. 2026

- Nová stránka **Upozornění do mobilu** (v menu ve skupině **Ochrana**, hned pod Upozornění). Je na ní všechno,
  co bylo v Nastavení pod „Upozornění do mobilu“: kanál Telegram nebo ntfy, zkušební zpráva, Najít chat ID,
  druhy upozornění, noční klid, prahy signálu LTE, denní a týdenní souhrn, **Hlídání Hlídače zvenku**
  (healthchecks.io) a **Hlídání webů**.
- Nahoře na stránce je hned vidět, kam upozornění chodí (Telegram, ntfy nebo nikam), jestli je zapnutý noční
  klid, kdy Hlídač naposledy něco do mobilu poslal, jestli je zapnuté hlídání zvenku a kolik webů hlídá.
  Tokeny ani téma ntfy se tam nikdy nezobrazují.
- Formulář funguje úplně stejně jako dřív: změna kanálu, tokenu, chatu nebo adresy hlídání zvenku chce heslo
  do Hlídače, uložený token se nezobrazuje a celé téma ntfy ukáže jen tlačítko „Ukázat téma ntfy“ po zadání
  hesla (odkaz Zpět z něj vede na novou stránku).
- V Nastavení je místo těchto oddílů odkaz „Přesunuto → Upozornění do mobilu“. Staré záložky a odkazy
  (např. Nastavení#notify nebo Nastavení#weby) se samy přesměrují na novou stránku.

## 1.22.0 – 13. 12. 2026

- Nová stránka **Router** (v menu ve skupině **Internet a router**, hned pod Signál a odezva). Všechno kolem
  routeru je teď pohromadě: tlačítko **Pustit mě do routeru (5 min)** / *Číst router hned*, **Nastavení měření
  s heslem k routeru** (zapnutí měření, adresa routeru, interval, test rychlosti), **Zabezpečení routeru**
  a kontrola nového firmwaru (dřív v Nastavení), **SMS z routeru**, **buňka LTE** a **síla Wi-Fi u zařízení**.
- Nahoře na stránce Router je hned vidět router, jestli je přihlášení k routeru nastavené (heslo se nikdy
  nezobrazuje), kdy Hlídač naposledy přečetl signál z routeru a kolik bodů zabezpečení je v pořádku.
- Heslo k routeru funguje jako dřív: prázdné pole heslo nemění a změna adresy routeru uložené heslo smaže.
- Nová ochrana: heslo k routeru nesmí být stejné jako heslo do Hlídače (správce hesel ho tam umí omylem
  doplnit). V takovém případě se nastavení měření neuloží a stránka napíše proč. Formulář má navíc skrytý
  štítek pro správce hesel, aby heslo k routeru neukládaly jako heslo do Hlídače. Hlavička stránky Router
  ukazuje jen jméno nebo IP routeru, nikdy jméno a heslo, kdyby byly zapsané v adrese.
- Stránka Signál a odezva (dřív Připojení) ukazuje dál signál, odezvu, výpadky, spotřebu dat, rychlost, příčiny,
  počasí a import z `lte_monitor.py`; na místě přesunutých oddílů je odkaz „Přesunuto → Router“. Stejný
  odkaz je v Nastavení místo Zabezpečení routeru. Staré záložky (např. Připojení#nastaveni nebo
  Nastavení#router) se samy přesměrují na stránku Router a tlačítka fungují jako dřív.
- Tlačítko *Zadat nové heslo* na Přehledu (když router odmítne heslo) vede rovnou na stránku Router.
- Menu: skupina Připojení se jmenuje **Internet a router**; položka SMS z routeru vede na stránku Router.

## 1.21.0 – 13. 12. 2026

- Nová stránka **Blokování** (v menu ve skupině **Ochrana**): blokování reklam a sledování, pozastavení,
  výjimky „Nikdy neblokovat“, nejčastěji blokované domény a seznamy reklamních a sledovacích domén jsou teď
  pohromadě na jednom místě. Nahoře je hned vidět, jestli Hlídač blokuje, kolik zablokoval za 24 h a kolik domén
  je ve stažených seznamech. Delší vysvětlení je schované pod „Jak to funguje“.
- V Nastavení tyto oddíly už nejsou – je tam jen odkaz „Přesunuto → Blokování“. Staré záložky
  (např. Nastavení#blokovani) se samy přesměrují na novou stránku a tlačítka fungují jako dřív.
- Menu: nová skupina **Ochrana** s položkami Upozornění (přesunuto z Historie) a Blokování.
- Přehled: když je blokování zapnuté, ukazuje řádek „zablokováno za 24 h“ s odkazem na stránku Blokování
  (stejné číslo, počítá se nejvýš jednou za 5 minut).
- Domény: nahoře přepínač **Všechny | Telemetrie a sledování**. Položka Telemetrie a sledování v menu zůstává.

## 1.20.0 – 13. 12. 2026

- Vzhled ani umístění ničeho se nemění – jde o přípravu na přehlednější stránky v dalších verzích.
- Počty, které jsou na Raspberry Pi pomalé (zablokované dotazy, velikost databáze, nejčastěji blokované
  domény), se teď počítají na jednom místě a nejvýš jednou za 5 minut pro všechny stránky. Nastavení a Stav
  systému se proto načítají rychleji a ukazují stejné číslo.
- Stav systému: u DNS je „zablokováno za 24 h“ – stejné číslo jako v Nastavení u blokování
  (dřív se tu ukazoval údaj z hodinového rozboru, který se od Nastavení mohl lišit).

## 1.19.0 – 13. 12. 2026

- Nová stránka **Kde co najdu** (v menu pod Systém): rejstřík všech funkcí Hlídače seřazený podle témat,
  u každé odkaz rovnou na správný oddíl stránky. Najdeš tam i staré názvy (např. „Nastavení → Zálohy“).
- Hledání v hlavičce teď hledá i funkce: napiš třeba „router“, „záloha“ nebo „Telegram“ a nahoře se ukáže
  **Funkce Hlídače** s odkazy (domény se vypisují pod tím jako dosud).
- Stav systému: nový oddíl **Databáze** – velikost souboru, počet uložených dotazů a domén a kolik dní se
  dotazy uchovávají. Počty se přepočítávají nejvýš jednou za 5 minut, aby stránka Raspberry Pi nezatěžovala.
- Nic se nepřesunulo, všechny stránky a nastavení jsou tam, kde byly.

## 1.18.0 – 13. 12. 2026

- Blokování reklam: v Nastavení u blokování je nový rozbalovací seznam **Nejčastěji blokované domény za 24 h**
  (kolik dotazů a z kolika zařízení). U každé domény je tlačítko **Nikdy neblokovat** – když něco nefunguje,
  doménu tím jedním kliknutím pustíš.
- Příručka: nový oddíl Blokování reklam a sledování (jak zapnout, co dělat, když něco nejde).

## 1.17.0 – 13. 12. 2026

- DNS: když router na dotaz do 1 s neodpoví, Hlídač mu ho pošle znovu (po 1 a 2 s). Ztracený dotaz tak nečeká
  celé 3 s a stránky se méně „zaseknou“. Déle než dřív se nečeká nikdy – po 3 s přijde odpověď jako dosud.
  Na stránce Stav systému (Proč je DNS pomalé) je vidět, kolikrát se dotaz poslal znovu a kolikrát pak přišla
  odpověď dřív, než by vypršely 3 s.
  Vypnout jde v `hlidac.toml` (`[dns] opakovat = false`).

## 1.16.1 – 13. 12. 2026

- Proč je DNS pomalé: nový rozpad **podle typu dotazu** (A = adresa IPv4, AAAA = IPv6, HTTPS) a u nejpomalejších
  domén sloupec „chyby podle typu“. Když většina výpadků připadá na jeden typ dotazu, rozbor to napíše jako odhad: nejspíš
  nejde o pomalé LTE obecně, ale o to, že router tenhle druh dotazu nevyřizuje spolehlivě.
- Oprava: rozbor už mylně nepodezírá Hlídač. Měřená doba je jen čekání na odpověď routeru (práce Hlídače v ní
  není) a s přímým dotazem na router se teď porovnává typický dotaz (medián), ne ten nejpomalejší.

## 1.16.0 – 13. 12. 2026

- Kontrola po aktualizaci: v Nastavení → Aktualizace je nový odkaz „Zkontrolovat po aktualizaci“
  (z terminálu `python -m hlidac overit`). Jen čte a během chvilky ukáže, jestli běží web a DNS,
  jestli je databáze v pořádku a ve správné verzi, jak čerstvá je záloha, kolik je místa na kartě
  a jestli běží služba. Každý řádek je OK, POZOR nebo CHYBA; při CHYBA poradí návrat na předchozí verzi.
- Nový návod docs/VYDANI.md: co udělat před aktualizací, jak ji zkontrolovat a co dělat, když něco nejde.

## 1.15.0 – 13. 12. 2026

- Hlídač každých 5 minut zapíše vytížení počítače: volnou paměť, použitý swap, vytížení procesoru, zátěž,
  teplotu a jestli se procesor zpomaloval. Měření se drží 30 dní.
- Na stránce Stav systému je nová sekce „Vytížení Raspberry Pi (7 dní)“ s mediánem a horšími 5 % měření
  a krátkým vyhodnocením (např. „Paměť stačí“ nebo „Paměti je málo – zvážit zram“). Podle ní jde rozhodnout,
  jestli Raspberry Pi stačí. Hlídač jen měří – nic neinstaluje, systém nemění a žádná upozornění neposílá.

## 1.14.0 – 13. 12. 2026

- Stránka Stav ukazuje, kdy byla záloha naposledy mimo SD kartu (stažená nebo zkopírovaná na flashku).
  Když je to víc než 7 dní, přijde upozornění „Stav Hlídače“ – nejvýš jednou za týden.
- Nové nastavení „Kopírovat zálohy také do adresáře“ (Nastavení → Zálohy databáze): po každé denní záloze
  se do zadaného adresáře, třeba na flashku, uloží šifrovaná kopie (`.db.gz.sifr`) a drží se posledních 7.
  Šifruje se heslem do Hlídače platným v době vzniku kopie; po změně hesla jdou starší kopie otevřít jen starým
  heslem. Kopii z flashky obnoví jen Hlídač 1.14.0 a novější (stažené zálohy fungují i ve starších).
  Vytažená flashka nic nerozbije a na SD kartu se místo ní nic nezapíše, jen to ukáže Stav.
- Instalace připraví adresář `/media/hlidac-zaloha` pro flashku a dovolí službě zapisovat jen tam.
  Jak flashku připojit, popisuje návod Přechod na Raspberry Pi, oddíl F.
- Tlačítko „Ověřit poslední zálohu“ zkontroluje, že nejnovější záloha jde otevřít a není poškozená.

## 1.13.0 – 13. 12. 2026

- Hlídač pozná, když je v domácí síti zapnuté IPv6. Router MR600 pak rozdává IPv6 DNS operátora (Vodafone) a zařízení
  (hlavně Windows) se ptají jeho místo Hlídače – Hlídač jejich provoz nevidí a neblokuje.
  Na stránce Stav systému je nový řádek „IPv6 v domácí síti“ a do mobilu přijde upozornění (nejvýš jednou za den).
- Řešení je v README → Varianta B, krok 4: v routeru nový profil APN s typem IPv4. Tailscale ani kontejnery
  falešný poplach nevyvolají.

## 1.12.0 – 13. 12. 2026

- Stránka Stav systému má novou část **Proč je DNS pomalé**: rozbor za 24 hodin zvlášť pro běžné odpovědi,
  neexistující jména, chyby a dotazy, na které router neodpověděl do 3 s (ty samy umí vytáhnout
  „95 % dotazů“ přes sekundu). Ukáže nejpomalejší domény, přípony (např. interní `.loc`), zařízení s nejvíc
  dotazy, porovnání s přímým dotazem na router a krátké vyhodnocení – co je změřené a co jen odhad.
- Na stránce Stav je paměť samotného Hlídače (teď a špička za 24 h) a swap. Když Hlídač zabírá víc než
  300 MB, přijde upozornění „Stav Hlídače“, nejvýš jednou za 6 hodin.
- Na Raspberry Pi stránka ukazuje, kolik MB se za posledních 24 h zapsalo na SD kartu.
- Odezva DNS se počítá jednou za hodinu v údržbě, ne při každém otevření stránky (méně zátěže pro Raspberry Pi).

## 1.11.0 – 13. 12. 2026

- Nové upozornění **„Signál LTE horší než obvykle“**: když je signál dvě hodiny po sobě slabší než obvykle
  ve stejnou hodinu dne (RSRP o víc než 6 dB nebo SNR o víc než 4 dB proti posledním 14 dnům), přijde zpráva,
  o kolik je horší, a možná příčina – déšť, sníh nebo vítr (se zapnutým počasím) nebo nedávné přepnutí buňky.
  Nejvýš jednou za 24 hodin, při výpadku internetu ne a bez aspoň 7 dní měření taky ne. Zapnuté je hned,
  vypnout a změnit hranice jde v Nastavení → Upozornění do mobilu.
- **Noční klid** (Nastavení → Upozornění do mobilu, výchozí vypnutý, při zapnutí 22:00–7:00): v noci se
  do mobilu posílá jen to důležité – výpadek internetu, nové zařízení, neobvyklé odesílání dat, SMS a vážná
  upozornění (škodlivá doména, nefunkční DNS). Ostatní zůstane v Hlídači a ráno přijde jedna zpráva
  „Během noci: …“ s počty. Souhrn přijde i tehdy, když se Hlídač v noci restartuje.

## 1.10.0 – 12. 12. 2026

- Hlídač podporuje jen Linux: Raspberry Pi a PC s Linuxem (např. Linux Mint). Na Raspberry Pi se nic nemění.
- Na Windows se Hlídač už neinstaluje: zmizely `Instalovat.bat`, zkušební `Vyzkouset.bat` a ikona u hodin.
  Zkušební verze bez instalace jde na Linuxu dál spustit příkazem `python -m hlidac.zkusebni`.
- Import historie LTE z `lte_log.csv` (stránka Připojení, `hlidac-import`) zůstává.

## 1.9.0 – 12. 12. 2026

- Stažená záloha je zašifrovaná heslem do Hlídače, které zadáte při stažení (soubor `.db.gz.sifr`).
  Kdo soubor najde, heslo k routeru ani tokeny z něj nepřečte. Heslo si zapamatujte – bez něj zálohu neobnovíte.
  Ochrana je tak silná, jak silné je heslo do Hlídače – doporučujeme delší heslo.
- Obnova ze šifrované zálohy chce navíc „heslo zálohy“ = heslo do Hlídače platné v době stažení (když je stejné
  jako současné, pole nechte prázdné). Starší zálohy `.db.gz` jdou obnovit jako dřív. Po obnově se znovu přihlásíte.
- Zálohy stažené dřív šifrované nejsou – jestli je máte na počítači, flashce nebo v cloudu, smažte je
  a stáhněte novou.
- Záložní karta se starší verzí Hlídače šifrovanou zálohu neobnoví: buď na ní Hlídač nejdřív aktualizujte,
  nebo zálohu stáhněte se zaškrtnutým „bez šifrování“ (a po obnově ji smažte).
- Proti odposlechu Wi-Fi šifrování souboru nepomáhá (web Hlídače běží přes HTTP) – zálohu stahujte na kabelu
  nebo přes Tailscale.

## 1.8.0 – 12. 12. 2026

- Z venkovní jednotky Ecowitt WS69 se nově ukládá i směr větru, UV index a sluneční záření (dřív se zahazovaly).
  UV a záření se ukážou na stránce Čidla s grafem a na stránce Počasí; směr větru se ukládá jen jako poslední
  hodnoty v surových datech, do grafu se neprůměruje. Databáze se doplní sama, nic nemusíš dělat.

## 1.7.3 – 12. 12. 2026

- Texty na stránkách Připojení, Nastavení a Počasí už nepočítají s notebookem – Hlídač běží na Raspberry Pi.
  Na stránce Počasí je adresa pro meteostanici Ecowitt uvedená jako adresa Raspberry Pi a poznámka, že stanice
  měří u plotu ve výšce asi 1,5 m (vítr tam bývá slabší než na oficiálních stanicích).
- Dokumentace sjednocená: včelí váha na deskách Heltec V4.3 s článkem Li-ion 18650, meteostanice WS69 + GW2000
  + WH31, přechod na Raspberry Pi zapsaný jako hotový, nový návod k prvnímu zapojení meteostanice.

## 1.7.2 – 12. 12. 2026

- Bezpečnost aktualizací: Hlídač nainstaluje jen verzi, která prošla hlavní větví a testy na GitHubu.
  Kdyby se do ověřené větve dostala změna jinou cestou, aktualizace se zastaví a Hlídač běží dál ve staré
  verzi. Když GitHub zrovna neodpoví na kontrolu, aktualizace se odloží (nic se nepokazí).
- Návod: SSH na Raspberry Pi jen klíčem (Přechod na Raspberry Pi, krok 11), Tailscale nově pro Raspberry Pi
  s omezením přístupu jen na web Hlídače.

## 1.7.1 – 12. 12. 2026

- Oprava: aktualizace se občas zastavila hned na začátku s hláškou `chmod: cannot access
  '/var/lib/hlidac/hlidac.db-shm'` (běžící Hlídač zrovna smazal dočasný soubor databáze). Nic se
  nepokazilo – Hlídač běžel dál ve staré verzi – teď už aktualizace doběhne.

## 1.7.0 – 12. 12. 2026

- Mapa pokrytí Wi-Fi (menu Síť → Mapa Wi-Fi): nahrajete obrázek pozemku, na mobilu klepnete, kde stojíte,
  a uložíte sílu signálu – ručně (číslo z aplikace WiFiAnalyzer), nebo z měřidla (čidlo, které posílá
  sílu Wi-Fi, třeba přijímač včelí váhy na powerbance). Body se vybarví podle toho, co tam pojede (kamera,
  sekačka, čidla), a když je někde signál slabý, mapa ukáže, kam dát opakovač. Z fotky se odstraní poloha GPS.
- Obrázek pozemku nemusíte shánět: stačí zadat souřadnice domu (z Mapy.cz nebo Google Map) a Hlídač stáhne
  letecký snímek z ČÚZK (zdarma, výřez 150–600 m).

## 1.6.0 – 12. 12. 2026

- Příprava mapy pokrytí Wi-Fi: Hlídač jednou denně zjistí, jestli router vydává sílu signálu jednotlivých
  zařízení na Wi-Fi (Připojení → Síla Wi-Fi u zařízení). Podle toho půjde mapa pozemku měřit jen
  telefonem, nebo bude potřeba přenosné měřidlo. Ukládají se jen názvy polí a čísla síly signálu.

## 1.5.0 – 12. 12. 2026

- Aktualizace systému Raspberry Pi: Hlídač jednou denně v noci zjistí, kolik aktualizací systému čeká
  a kolik z nich je bezpečnostních (Stav systému → Aktualizace systému). Bezpečnostní aktualizace
  připomene do mobilu nejvýš jednou týdně, nové jádro čekající na restart jednou. Sám nic neinstaluje
  ani nerestartuje – postup i s kopií karty před aktualizací je přímo na stránce.

## 1.4.0 – 10. 12. 2026

- Nová stránka LTE, nebo Starlink? (v menu pod Připojení): porovná vaše změřené LTE (rychlost, večerní
  propady, ztráty, výpadky, spotřeba dat, signál) s typickým Starlinkem v Česku a ceníkem, spočítá rozdíl
  v ceně a jak dlouho trvá stažení 100 GB. Ceny LTE i Starlinku jde zadat přímo na stránce.

## 1.3.0 – 10. 12. 2026

- Blokování reklam a sledování (Nastavení → Blokování reklam a sledování), výchozí vypnuté. Blokuje jen
  domény ze stažených seznamů (přesný název) a ručně označené domény, zvlášť se zapíná reklama,
  sledování, telemetrie a škodlivé domény. Služby, které Hlídač potřebuje (aktualizace, Telegram…),
  se neblokují nikdy. Výjimky, pozastavení na 30 min / 4 h a ruční kategorie domény (Domény) mají přednost.
  Funguje, až je Hlídač DNS celé sítě.

## 1.2.0 – 10. 12. 2026

- Hlídání vlastních webů (Nastavení → Hlídání webů): Hlídač každých 5 minut otevře zadané adresy
  (třeba Správu SSZ nebo StockWatcher). Když web neběží, přijde zpráva do mobilu, po obnovení další
  s délkou výpadku. Když doma nejde internet, nehlásí nic.

## 1.1.0 – 10. 12. 2026

- Probuzení počítače na dálku (Wake-on-LAN): na stránce zařízení tlačítko Probudit. Hodí se pro herní PC,
  když na něm potřebujete lokální AI nebo vzdálenou plochu. Počítač musí být připojený kabelem a mít
  probouzení povolené v BIOSu (návod v README).

## 1.0.1 – 10. 12. 2026

- Stav systému zase ukazuje napájení i na novém Raspberry Pi OS: čte se z čidla napětí, protože
  dřívější cesta v novém jádře chybí. Upozornění na podpětí do mobilu tak funguje i tam.

## 1.0.0 – 10. 12. 2026

První verze s číslem a první verze na Raspberry Pi.

- Hlídač běží na Raspberry Pi 3B+ jako stále zapnutý domácí DNS. Na notebooku už ho není potřeba spouštět.
- Číslo verze a stránka Co je nového (tahle). Číslo je vidět nahoře u stavu DNS a v Nastavení → Aktualizace,
  u návratu zpět je vidět i číslo předchozí verze.
- Spotřeba dat: chybné čtení počítadla routeru už nepřipíše stovky GB za minutu. Starší data se při prvním
  spuštění přepočítají.
- Tlačítko Pustit mě do routeru (5 min) na stránce Signál a odezva: router pustí do správy jen jedno
  přihlášení, Hlídač se proto na chvíli stáhne.
- Telegram: chat ID musí být číslo (prohlížeč sem doplňoval uložené jméno), Najít chat ID rovnou zapne
  Telegram a hlášky se ukazují u nastavení upozornění.
- Instalace: v rozbalené složce už nevznikají soubory, které jde smazat jen přes sudo. Po aktualizaci se
  nevypisují kroky pro první instalaci.

## Před verzí 1.0.0 (27. 11. – 9. 12. 2026)

Vývoj bez čísel verzí. To hlavní:

- DNS senzor celé domácnosti, přehled domén, reklam a telemetrie, známá a neznámá zařízení.
- Měření LTE z routeru: signál, buňky, výpadky, spotřeba dat, SMS z routeru, hlídání nastavení routeru.
- Upozornění do mobilu (Telegram, ntfy), denní a týdenní souhrny, upozornění na neobvyklý tok dat.
- Počasí a jeho vliv na LTE, mapa srážek, příjem z meteostanice Ecowitt, vlastní čidla, včelí váha.
- Bezpečná aktualizace jedním klikem (zkouška před přepnutím, návrat zpět), zálohy, hlídací pes.
- Stav systému Raspberry Pi (teplota, napájení, místo) a zobrazení na telefonu.
