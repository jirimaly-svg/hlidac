"""Nastavení: aktualizace, zálohy, router, upozornění, seznamy, heslo; stránky Upozornění do mobilu (/mobil),
Zálohy (/zalohy) a Aktualizace (/aktualizace)."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response,
                               StreamingResponse)

from .. import backup, fwcheck, hubtoken, notify, sifra, weby, zaloha_pc
from ..categorize import CATEGORIES
from ..lists import recategorize_all, update_source
from . import kontext
from .presun import z_stranky, zpet
from .app import TG_CHAT_RE, TG_TOKEN_RE, hash_password, log, running_as_service, verify_password


def register(app: FastAPI, ctx) -> None:
    """Zaregistruje cesty do aplikace; ctx nese sdílený stav z create_app."""
    svc = ctx.svc
    db = ctx.db
    render = ctx.render
    check_password = ctx.check_password
    list_job = {"running": False, "message": None}   # stav aktualizace seznamů na pozadí
    sessions = ctx.sessions
    trial = ctx.trial
    k = kontext.pro(svc)            # sdílené počty s mezipamětí (Stav, Nastavení, Přehled)

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, msg: str | None = None, at: str | None = None):
        # 1.24.0: Stav -> /stav, Aktualizace -> /aktualizace, Zálohy -> /zalohy (presun.PRESUNUTO)
        blocker = getattr(svc, "blocker", None)
        return render(request, "settings.html", cfg=svc.cfg, msg=msg, hub=hubtoken.status(db),
                      msg_at=at if at == "notify" else None,
                      job=list_job, ns=notify.load_settings(db), notifier=svc.notifier,
                      health_url=db.get_setting("health_ping_url") or "", health=getattr(svc, "health", None),
                      upd={"has_token": bool(db.get_setting("update_github_token"))},   # jen pro Soukromí
                      blk_on=bool(blocker and blocker.enabled),
                      presunuto=z_stranky("/settings"),
                      web_sites=weby.load_sites(db), web_state=weby.load_state(db),
                      oui=_oui_info())

    @app.get("/zalohy", response_class=HTMLResponse)
    def backups_page(request: Request, msg: str | None = None):
        """Zálohy databáze, kopie do adresáře (flashka) a obnova (do 1.23.0 v Nastavení, stejná id
        oddílů). Formuláře posílají dál na /settings/backup/… (adresy ani ověření hesla se nemění)."""
        resp = render(request, "zalohy.html", cfg=svc.cfg, msg=msg, **k.zalohy(), pc=zaloha_pc.status(db),
                      restored=getattr(svc, "restored", False), under_systemd=running_as_service())
        resp.headers["Cache-Control"] = "no-store"     # formuláře s heslem, adresář kopie
        return resp

    @app.get("/aktualizace", response_class=HTMLResponse)
    def update_page(request: Request, msg: str | None = None):
        """Aktualizace Hlídače a návrat na předchozí verzi (do 1.23.0 v Nastavení, id ``update``).
        Šablona schválně jen prostý HTML nad base.html (žádná makra): tlačítko „Vrátit předchozí
        verzi“ musí fungovat, i když se rozbije něco ze společných částí stránek."""
        try:
            resp = render(request, "aktualizace.html", msg=msg, upd=_update_ctx())
        except Exception as e:      # noqa: BLE001 - nouzová stránka bez Jinja, jen návrat na předchozí verzi
            log.warning("Stránku Aktualizace nešlo vykreslit, ukazuji nouzovou: %s", type(e).__name__)
            return _update_fallback()
        resp.headers["Cache-Control"] = "no-store"     # formulář tokenu GitHubu
        return resp

    def _update_fallback() -> HTMLResponse:
        """Holé HTML bez šablon a maker: když se stránka Aktualizace nevykreslí, musí jít aspoň vrátit
        předchozí verzi. Formulář je stejný jako v aktualizace.html (bez polí, jen potvrzení)."""
        from .. import update
        try:
            rollback = (not trial and update.can_update(svc.cfg.home) and bool(update.previous_release()))
        except Exception:           # noqa: BLE001
            rollback = False
        form = ("<form method='post' action='/settings/update/rollback' style='margin-top:8px' "
                "onsubmit=\"return confirm('Vrátit Hlídač na předchozí nainstalovanou verzi? DNS v síti na pár sekund "
                "vypadne. Data zůstanou (co přidala novější verze, starší jen nepoužije). Novější verzi pak nabídne "
                "Aktualizace znovu.')\"><button class='btn'>Vrátit předchozí verzi</button></form>") if rollback else ""
        return HTMLResponse("<!doctype html><meta charset='utf-8'><title>Aktualizace · Hlídač</title>"
                            "<link rel='stylesheet' href='/static/app.css'><main style='max-width:640px;margin:40px auto'>"
                            "<h1>Aktualizace</h1><p>Stránku Aktualizace se nepodařilo zobrazit celou (podrobnosti "
                            "v hlidac.log). Hlídač i DNS běží dál.</p>" + form +
                            "<p class='small muted'>Kdyby ani to nešlo: přes SSH <span class='mono'>sudo hlidac-vratit</span>"
                            "</p><p><a class='btn small' href='/'>Přehled</a></p></main>",
                            headers={"Cache-Control": "no-store"})

    @app.get("/mobil", response_class=HTMLResponse)
    def mobile_page(request: Request, msg: str | None = None, at: str | None = None):
        """Upozornění do mobilu, hlídání Hlídače zvenku a hlídání webů (do 1.22.0 v Nastavení, stejná
        id oddílů). Formuláře posílají dál na /settings/notify… a /settings/weby (adresy se nemění).
        Tokeny se do šablony nedostanou jinak než dosud: ns.tg_token jen jako „uložen“, ntfy téma
        jen zkrácené v placeholderu, celé až přes /settings/notify/show-topic s heslem."""
        resp = render(request, "mobil.html", msg=msg, msg_at=at if at in ("notify", "weby") else None,
                      ns=notify.load_settings(db), notifier=svc.notifier,
                      health_url=db.get_setting("health_ping_url") or "", health=getattr(svc, "health", None),
                      web_sites=weby.load_sites(db), web_state=weby.load_state(db))
        resp.headers["Cache-Control"] = "no-store"     # stránka nese ping URL hlídání zvenku a chat ID
        return resp

    @app.get("/blokovani", response_class=HTMLResponse)
    def blocking_page(request: Request, msg: str | None = None):
        """Blokování reklam a sledování a seznamy domén (do 1.20.0 v Nastavení, stejná id oddílů).
        Formuláře posílají dál na /settings/blocking… a /settings/lists/… (adresy se nemění)."""
        with db.session() as conn:
            sources = [dict(r) for r in conn.execute("SELECT * FROM list_sources ORDER BY id")]
        return render(request, "blokovani.html", sources=sources, msg=msg, job=list_job, blk=_blocking_ctx())

    def _oui_info() -> dict:
        from .. import oui
        return oui.info()

    # ------------------------------------------------------------ aktualizace
    def _update_ctx() -> dict:
        return k.aktualizace()

    def _upd(msg: str):
        return zpet("/settings", "update", msg)

    def _check_now() -> str:
        from .. import update
        db.set_setting("update_checked", str(int(time.time())))
        try:
            latest = update.check_latest(db.get_setting("update_github_token") or "")
        except RuntimeError as exc:
            db.set_setting("update_error", str(exc))
            return f"Kontrola selhala: {exc}"
        db.set_setting("update_error", "")
        db.set_setting("update_latest", json.dumps(latest))
        newer = update.is_newer(latest)
        if newer is None:
            return f"Na GitHubu je verze z {update.fmt_date(latest['date'])} ({latest['sha']}); tahle kopie verzi nezná"
        return (f"Je k dispozici nová verze z {update.fmt_date(latest['date'])}: {latest['message']}" if newer
                else "Máš nejnovější verzi")

    @app.post("/settings/update/token")
    def update_token(token: str = Form(""), clear: str = Form("")):
        from .. import update
        if clear:
            db.set_setting("update_github_token", "")
            return _upd("Token smazán")
        token = token.strip()
        if not update.valid_token(token):
            return _upd("Tohle nevypadá jako token GitHubu (github_pat_… nebo ghp_…)")
        db.set_setting("update_github_token", token)
        return _upd("Token uložen. " + _check_now())

    @app.post("/settings/update/check")
    def update_check():
        return _upd(_check_now())

    @app.post("/settings/update/run")
    def update_run():
        from .. import update
        if trial or not update.can_update(svc.cfg.home):
            return _upd("Aktualizace z webu jde jen v instalaci na Linuxu")
        if not db.get_setting("update_github_token"):
            return _upd("Nejdřív vlož token GitHubu")
        update.request_update(svc.cfg.home)
        return _upd("Aktualizace spuštěna – Hlídač se za chvíli na pár desítek sekund vypne. "
                    "Stránka se sama obnoví.")

    @app.post("/settings/update/rollback")
    def update_rollback():
        from .. import update
        if trial or not update.can_update(svc.cfg.home):
            return _upd("Návrat na předchozí verzi jde jen v instalaci na Linuxu")
        st = update.last_state() or {}
        if update.pending(svc.cfg.home) or st.get("state") == "running":
            return _upd("Právě běží aktualizace nebo návrat – počkej, až doběhne")
        if not update.previous_release():
            return _upd("Starší verze není k dispozici")
        update.request_rollback(svc.cfg.home)
        return _upd("Návrat na předchozí verzi spuštěn – Hlídač se za chvíli na pár sekund vypne. "
                    "Stránka se sama obnoví.")

    # ------------------------------------------------------------ zálohy
    def _bak(msg: str):
        return zpet("/settings", "backup", msg)

    @app.post("/settings/backup/now")
    def backup_now():
        path = svc.backup_if_due(force=True, copy_wait=False)   # kopie na flashku ve vlákně
        if not path:
            return _bak("Záloha se nepodařila: " + (db.get_setting("backup_error") or "neznámá chyba"))
        return _bak(f"Záloha vytvořena: {path.name}")

    @app.post("/settings/backup/download")
    def backup_download(request: Request, name: str = Form(...), password: str = Form(""),
                        plain: str = Form("")):
        # Záloha obsahuje i heslo k routeru a tokeny (posudek S3): stažení chce heslo do GUI
        # znovu, i když je uživatel přihlášený (otevřený prohlížeč, sdílený počítač).
        err = check_password(request, password)
        if err:
            return _bak(f"Záloha se nestáhla: {err} Pro stažení zálohy zadej heslo do Hlídače.")
        path = backup.backup_path(svc.cfg.home, name)
        if not path:
            raise HTTPException(404, "Záloha nenalezena")
        if plain:          # jen pro obnovu do starší verze Hlídače, která šifrovanou zálohu nezná
            db.set_setting("backup_downloaded", str(int(time.time())))   # /stav hlídá stáří kopie mimo kartu
            log.info("Záloha %s stažena bez šifrování", name)
            return FileResponse(path, media_type="application/gzip", filename=name)
        # Stažená záloha se šifruje heslem, kterým se právě ověřil (posudek poradce, fáze 1 P2).
        try:
            chunks = sifra.encrypt_stream(path, password)
        except Exception as e:      # chybějící pycryptodome, disk …; podrobnosti (ani heslo) ven nesmí
            log.warning("Šifrovanou zálohu nešlo připravit: %s", type(e).__name__)
            return _bak("Záloha se nestáhla: šifrovanou kopii nešlo připravit (třeba chybí knihovna "
                        "pycryptodome). Aktualizuj Hlídač, nebo stáhni zálohu bez šifrování.")
        db.set_setting("backup_downloaded", str(int(time.time())))
        log.info("Záloha %s stažena šifrovaně", name)
        fname = name + sifra.SUFFIX
        return StreamingResponse(chunks, media_type="application/octet-stream",
                                 headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    # ------------------------------------------------------------------ stahování na PC (1.46.0)
    plna_stazeni: list[float] = []      # strop: web běží ve stejném procesu jako DNS

    @app.get(zaloha_pc.PATH)
    def backup_for_pc(request: Request):
        if not getattr(request.state, "zaloha_ok", False):      # přihlášená relace nestačí
            return JSONResponse({"detail": "Chybí token zálohy"}, status_code=401)
        items = zaloha_pc.regular_backups(svc.cfg.home)
        have = (request.headers.get("if-none-match") or "").strip().strip('"')
        for b in items:
            if b["name"] == have:
                zaloha_pc.confirm(db, b["ts"])      # PC ji má uloženou
        if not items:
            return JSONResponse({"detail": "Zatím žádná záloha"}, status_code=404)
        if items[0]["name"] == have:
            return Response(status_code=304, headers={"ETag": f'"{have}"'})
        blob = zaloha_pc.key_blob(db)
        if not blob:
            return JSONResponse({"detail": "Klíč nesedí k heslu – vydej na stránce Zálohy nový token"},
                                status_code=409)
        now = time.time()
        plna_stazeni[:] = [t for t in plna_stazeni if now - t < 3600]
        if len(plna_stazeni) >= 6:
            return JSONResponse({"detail": "Příliš mnoho stažení"}, status_code=429,
                                headers={"Retry-After": "3600"})
        name = items[0]["name"]
        path = backup.backup_path(svc.cfg.home, name)
        try:
            if not path:
                raise FileNotFoundError(name)
            length = sifra.encrypted_len_key(path.stat().st_size)
            chunks = sifra.encrypt_stream_key(path, blob)
        except Exception as e:      # noqa: BLE001 - smazaná mezitím, chybí knihovna; podrobnosti ven nesmí
            log.warning("Zálohu pro PC nešlo připravit: %s", type(e).__name__)
            return JSONResponse({"detail": "Zálohu teď nešlo připravit"}, status_code=503)
        plna_stazeni.append(now)
        return StreamingResponse(chunks, media_type="application/octet-stream",
                                 headers={"ETag": f'"{name}"', "Content-Length": str(length),
                                          "Cache-Control": "no-store"})

    @app.post("/settings/pcbackup/token")
    def pc_token_new(request: Request, password: str = Form("")):
        err = check_password(request, password)
        if err:
            return _bak(f"Token se nevytvořil: {err} Zadej heslo do Hlídače.")
        try:
            token = zaloha_pc.generate(db, password)
        except Exception as e:      # noqa: BLE001 - heslo ani podrobnosti ven nesmí
            log.warning("Klíč pro zálohu na PC nešlo připravit: %s", type(e).__name__)
            return _bak("Token se nevytvořil: klíč pro šifrování nešlo připravit")
        resp = render(request, "zaloha_token.html", token=token)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/settings/pcbackup/revoke")
    def pc_token_revoke(request: Request, password: str = Form("")):
        err = check_password(request, password)
        if err:
            return _bak(f"Token se nezrušil: {err} Zadej heslo do Hlídače.")
        zaloha_pc.revoke(db)
        return _bak("Stahování na PC je vypnuté, token přestal platit. Soubory na PC zůstaly.")

    @app.post("/settings/backup/restore")
    def backup_restore(request: Request, file: UploadFile = File(...), gui_password: str = Form(""),
                       backup_password: str = Form("")):
        # Obnova nahradí všechno včetně hesla do Hlídače a kanálu upozornění - bez hesla by si
        # kdokoli s přihlášenou relací nahrál vlastní databázi a Hlídač převzal.
        err = check_password(request, gui_password)
        if err:
            return _bak(f"Obnova nepřipravena: {err} Obnova ze zálohy chce heslo do Hlídače.")
        # Šifrovaná záloha: heslo do Hlídače z doby stažení. Prázdné pole = stejné jako současné heslo.
        err = backup.stage_restore(file.file, svc.cfg.home, password=backup_password or gui_password)
        if err:
            return _bak(f"Obnova nepřipravena: {err}")
        if running_as_service():                # služba systemd: po ukončení ji systemd spustí znovu
            def _restart():
                time.sleep(1.5)
                try:
                    svc.stop()
                finally:
                    os._exit(75)                # nenulový kód -> Restart=on-failure
            threading.Thread(target=_restart, daemon=True).start()
            return _bak("Záloha nahrána. Hlídač se teď restartuje a obnoví ji – za 10–20 s obnov stránku "
                        "a přihlas se heslem, které platilo v době zálohy.")
        return _bak("Záloha nahrána. Obnova proběhne při příštím spuštění: ukonči Hlídač (ikona vedle hodin → "
                    "Ukončit) a spusť ho znovu. Pak se přihlas heslem, které platilo v době zálohy.")

    @app.post("/settings/backup/verify")
    def backup_verify():
        name, err = backup.verify_latest(svc.cfg.home)
        if not name:
            return _bak(f"Není co ověřit: {err}")
        if err:
            log.warning("Ověření zálohy %s: %s", name, err)
            return _bak(f"Záloha {name} NENÍ v pořádku: {err}. Klikni na „Zálohovat teď“ a ověř novou.")
        return _bak(f"Záloha {name} je v pořádku (databáze jde otevřít a kontrola integrity prošla).")

    @app.post("/settings/backup/copy")
    def backup_copy(request: Request, directory: str = Form(""), password: str = Form(""),
                    clear: str = Form("")):
        if clear or not directory.strip():
            db.set_setting(backup.S_COPY_DIR, "")
            db.set_setting(backup.S_COPY_KEY, "")
            db.set_setting(backup.S_COPY_ERROR, "")
            return _bak("Kopie záloh do adresáře vypnuta (soubory, které tam už jsou, zůstaly)")
        directory = directory.strip()
        if any(c in directory for c in "\r\n\x00") or len(directory) > 300 or not Path(directory).is_absolute():
            return _bak("Kopie nenastavena: zadej úplnou cestu k adresáři (začíná /)")
        # Kopie se šifruje heslem do Hlídače: ověří se a odvodí se z něj klíč (heslo se neukládá).
        err = check_password(request, password)
        if err:
            return _bak(f"Kopie nenastavena: {err} Pro nastavení kopie zadej heslo do Hlídače.")
        problem = backup.copy_dir_problem(directory)
        if Path(directory).resolve() == (Path(svc.cfg.home) / backup.DIR_NAME).resolve():
            return _bak("Kopie nenastavena: to je složka, kde zálohy už jsou")
        try:
            blob = sifra.derive_key_blob(password)
        except Exception as e:      # noqa: BLE001 - podrobnosti ani heslo ven nesmí
            log.warning("Klíč pro kopii záloh nešlo odvodit: %s", type(e).__name__)
            return _bak("Kopie nenastavena: klíč pro šifrování nešlo připravit")
        db.set_setting(backup.S_COPY_KEY, blob.hex())
        db.set_setting(backup.S_COPY_DIR, directory)
        db.set_setting(backup.S_COPY_ERROR, problem or "")
        msg = f"Kopie záloh do {directory} nastavena. Kopie vznikne při další denní záloze nebo po „Zálohovat teď“."
        if problem:
            msg += f" Teď to ale nepůjde: {problem}."
        return _bak(msg)

    @app.post("/settings/backup/cancel-restore")
    def backup_cancel_restore():
        backup.cancel_pending(svc.cfg.home)
        return _bak("Čekající obnova zrušena")

    @app.post("/settings/router-check")
    def router_check_now():
        svc.lte.check_config_now()
        return zpet("/settings", "router", "Kontrola routeru proběhne při nejbližším měření (do minuty)")

    @app.post("/settings/weby")
    def settings_weby(sites: str = Form("")):
        """Hlídání vlastních webů: seznam adres (řádek = adresa a volitelně jméno)."""
        from .. import weby
        parsed, errors = weby.parse_sites(sites)
        weby.save_sites(db, parsed)
        msg = f"Hlídané weby uloženy ({len(parsed)})" + (f" – přeskočeno: {', '.join(errors)}" if errors else "")
        if parsed:
            msg += ". První kontrola proběhne do 5 minut."
        return zpet("/settings", "weby", msg, at="weby")      # hláška u panelu webů

    @app.post("/settings/blocking")
    def settings_blocking(categories: list[str] = Form([]), allow: str = Form("")):
        """Blokování reklam a sledování: kategorie (žádná = vypnuto) a domény, které se nikdy neblokují."""
        from .. import blocking
        cats = [c for c in categories if c in blocking.BLOCKABLE]
        db.set_setting(blocking.SET_CATEGORIES, ",".join(cats))
        db.set_setting(blocking.SET_ALLOW, "\n".join(blocking.parse_allow(allow)))
        if getattr(svc, "blocker", None):
            svc.blocker.reload(db)
        log.info("Nastavení blokování změněno: %s", ",".join(cats) or "vypnuto")
        msg = ("Blokování zapnuto: " + ", ".join(CATEGORIES[c] for c in cats)) if cats else "Blokování vypnuto"
        return zpet("/settings", "blokovani", msg)

    @app.post("/settings/blocking/allow")
    def settings_blocking_allow(domain: str = Form("")):
        """Jedna doména ze seznamu nejčastěji blokovaných -> do „Nikdy neblokovat“ (zbytek seznamu zůstane)."""
        from .. import blocking
        new = blocking.parse_allow(domain)
        if not new:
            return zpet("/settings", "blokovani", "Neplatný název domény")
        cur = blocking.parse_allow(db.get_setting(blocking.SET_ALLOW) or "")
        if new[0] not in cur:
            cur.append(new[0])
            db.set_setting(blocking.SET_ALLOW, "\n".join(cur))
            if getattr(svc, "blocker", None):
                svc.blocker.reload(db)
            log.info("Doména přidána do výjimek blokování: %s", new[0])
        k.bez_blokovane(new[0])
        return zpet("/settings", "blokovani", f"{new[0]} se už nebude blokovat")

    @app.post("/settings/blocking/pause")
    def settings_blocking_pause(minutes: int = Form(30)):
        """Když něco nejde (aplikace, web): blokování na chvíli vypnout, pak se samo zapne."""
        from .. import blocking
        minutes = max(0, min(minutes, 24 * 60))
        db.set_setting(blocking.SET_PAUSE, str(time.time() + minutes * 60) if minutes else "0")
        if getattr(svc, "blocker", None):
            svc.blocker.reload(db)
        log.info("Blokování %s", f"pozastaveno na {minutes} min" if minutes else "obnoveno")
        msg = (f"Blokování pozastaveno na {minutes} min – pak se samo zapne" if minutes
               else "Blokování znovu běží")
        return zpet("/settings", "blokovani", msg)

    @app.post("/settings/router-firmware")
    def router_firmware(enabled: str = Form(""), action: str = Form("save")):
        if action == "check" and fwcheck.enabled(db):
            threading.Thread(target=fwcheck.check, args=(db,), name="fwcheck", daemon=True).start()
            msg = "Kontrola firmwaru běží – obnov stránku za pár vteřin"
        else:
            db.set_setting("fwcheck_enabled", "1" if enabled else "0")
            if enabled:
                db.set_setting("fwcheck_checked", "0")   # první kontrola při nejbližší údržbě
            msg = "Kontrola nového firmwaru zapnuta" if enabled else "Kontrola nového firmwaru vypnuta"
        return zpet("/settings", "router", msg)

    def _blocking_ctx() -> dict:
        return k.blokovani()

    def _back(msg: str):
        # zpráva se ukáže přímo u upozornění, ne nahoře na stránce, kam není vidět
        return zpet("/settings", "notify", msg, at="notify")

    @app.post("/settings/notify")
    def notify_settings(request: Request, channel: str = Form(""), ntfy_url: str = Form(""), ntfy_token: str = Form(""),
                        tg_token: str = Form(""), tg_chat: str = Form(""), detail: str = Form("full"),
                        new_device: str = Form(""), malware: str = Form(""), domains: str = Form(""),
                        router: str = Form(""), sms_fwd: str = Form(""), health: str = Form(""),
                        health_url: str = Form(""), weekly: str = Form(""), upload: str = Form(""),
                        activity: str = Form(""), daily: str = Form(""), daily_hour: int = Form(20),
                        daily_night: str = Form(""), info_digest: str = Form(""), sensors: str = Form(""),
                        lte_degraded: str = Form(""), lte_rsrp_db: int = Form(6), lte_snr_db: int = Form(4),
                        quiet: str = Form(""), quiet_from: str = Form("22:00"), quiet_to: str = Form("07:00"),
                        outage_min: int = Form(3), data_daily_mb: int = Form(0),
                        gui_password: str = Form("")):
        old = notify.load_settings(db)
        channel = channel if channel in ("ntfy", "telegram") else ""
        from urllib.parse import urlsplit
        if ntfy_url.strip() and "@" in urlsplit(ntfy_url.strip()).netloc:
            # Hlídač se k ntfy přihlašuje tokenem v hlavičce, ne jménem a heslem v adrese (to by se
            # neodeslalo a heslo by bylo v nastavení i v chybách) - proto adresu s @ neuložit
            return _back("Nic se neuložilo: adresa ntfy nesmí obsahovat přihlašovací údaje (znak @). "
                         "Přihlášení je přístupový token v poli níže.")
        # Kam upozornění chodí (a zapnutí přeposílání SMS s ověřovacími kódy) mění jen ten, kdo
        # zná heslo: jinak by si kdokoli s otevřeným přihlášeným Hlídačem přesměroval zprávy k sobě.
        tg_token = tg_token.strip()
        if tg_token and (not TG_TOKEN_RE.fullmatch(tg_token)
                         or verify_password(tg_token, db.get_setting("password_hash") or "")):
            # správce hesel umí do pole tokenu vyplnit heslo do Hlídače - to by pak odcházelo
            # v adrese na api.telegram.org
            return _back("Nic se neuložilo: token bota nemá správný tvar (číslo:znaky od @BotFather).")
        if tg_chat.strip() and not TG_CHAT_RE.fullmatch(tg_chat.strip()):
            # prohlížeč sem umí doplnit uložené jméno (např. „haha“) - Telegram by ho pak odmítl
            return _back("Nic se neuložilo: chat ID musí být číslo (zjistíš ho tlačítkem „Najít chat ID“ "
                         "nebo v Telegramu u @userinfobot). Pokud ho tam doplnil prohlížeč, přepiš ho.")
        old_health = db.get_setting("health_ping_url") or ""
        sensitive = (channel != old.channel
                     or health_url.strip() != old_health
                     or (ntfy_url.strip() and ntfy_url.strip() != old.ntfy_url)
                     or (tg_chat.strip() and tg_chat.strip() != old.tg_chat)
                     or bool(ntfy_token.strip()) or bool(tg_token.strip())
                     or (bool(sms_fwd) and not old.sms))
        if sensitive:
            err = check_password(request, gui_password)
            if err:
                return _back(f"Nic se neuložilo: {err} Změna kanálu, adresy upozornění nebo zapnutí "
                             "přeposílání SMS chce heslo do Hlídače.")
        if channel == "ntfy" and not (ntfy_url.strip() or old.ntfy_url):
            ntfy_url = notify.new_ntfy_url()
        sets = {
            "notify_channel": channel,
            "notify_ntfy_url": ntfy_url.strip() or old.ntfy_url,
            "notify_tg_chat": tg_chat.strip() or old.tg_chat,
            "notify_detail": "short" if detail == "short" else "full",
            "notify_new_device": "1" if new_device else "0",
            "notify_malware": "1" if malware else "0",
            "notify_domains": "1" if domains else "0",
            "notify_router": "1" if router else "0",
            "notify_sms": "1" if sms_fwd else "0",
            "notify_health": "1" if health else "0",
            "notify_weekly": "1" if weekly else "0",
            "notify_upload": "1" if upload else "0",
            "notify_activity": "1" if activity else "0",
            "notify_daily": "1" if daily else "0",
            "notify_daily_hour": str(max(0, min(daily_hour, 23))),
            "notify_daily_night": "1" if daily_night else "0",
            "notify_info_digest": "1" if info_digest else "0",
            "notify_sensors": "1" if sensors else "0",
            "notify_lte_degraded": "1" if lte_degraded else "0",
            "notify_lte_rsrp_db": str(max(1, min(lte_rsrp_db, 40))),
            "notify_lte_snr_db": str(max(1, min(lte_snr_db, 40))),
            "notify_quiet": "1" if quiet else "0",
            "notify_quiet_from": notify.hhmm(quiet_from, old.quiet_from),
            "notify_quiet_to": notify.hhmm(quiet_to, old.quiet_to),
            "notify_outage_min": str(max(0, min(outage_min, 1440))),
            "notify_data_daily_mb": str(max(0, min(data_daily_mb, 1_000_000))),
        }
        from ..health import valid_ping_url
        if not health_url.strip() or valid_ping_url(health_url):
            sets["health_ping_url"] = health_url.strip()
        if ntfy_token.strip():
            sets["notify_ntfy_token"] = ntfy_token.strip()
        if tg_token.strip():
            sets["notify_tg_token"] = tg_token.strip()
        for k, v in sets.items():
            db.set_setting(k, v)
        if sensitive:
            svc.notifier.last_error = None   # jiný kanál, token nebo adresa: stará chyba už neplatí
        if channel and not old.channel:
            svc.notifier.mark_current()   # starší upozornění už neposílat
        if daily and not old.daily and datetime.now().hour >= max(0, min(daily_hour, 23)):
            # zapnuto po nastavené hodině: dnešní souhrn už nechodí zpětně, první přijde zítra
            from ..summary import DAILY_SENT_KEY
            db.set_setting(DAILY_SENT_KEY, datetime.now().strftime("%Y-%m-%d"))
        return _back("Nastavení upozornění uloženo")

    @app.post("/settings/notify/test")
    def notify_test():
        st = notify.load_settings(db)
        if not st.ready:
            return _back("Nejdřív vyber a vyplň kanál upozornění")
        try:
            notify.send(st, "Hlídač: zkušební upozornění", "Upozornění do mobilu fungují.", "info")
        except Exception as exc:
            return _back(f"Zkušební upozornění se nepodařilo odeslat: {notify.describe_error(exc, st.channel)}")
        svc.notifier.last_error = None   # úspěšně odeslaná zpráva: chyba odesílání už neplatí
        return _back("Zkušební upozornění odesláno – zkontroluj mobil")

    @app.post("/settings/notify/telegram-chat")
    def notify_tg_chat(request: Request, tg_token: str = Form(""), gui_password: str = Form("")):
        if tg_token.strip() and (not TG_TOKEN_RE.fullmatch(tg_token.strip())
                                 or verify_password(tg_token.strip(), db.get_setting("password_hash") or "")):
            # stejně jako u uložení: heslo do Hlídače vyplněné do pole tokenu nesmí odejít na api.telegram.org
            return _back("Token bota nemá správný tvar (číslo:znaky od @BotFather).")
        # chat ID = poslední, kdo botovi napsal - bez hesla by si ho mohl „najít“ kdokoli
        err = check_password(request, gui_password)
        if err:
            return _back(f"Chat se nehledal: {err} Hledání chatu chce heslo do Hlídače.")
        token = tg_token.strip() or notify.load_settings(db).tg_token
        if not token:
            return _back("Vlož nejdřív token bota")
        try:
            chat = notify.telegram_chat_id(token)
        except Exception as exc:
            return _back(f"Chat se nepodařilo načíst: {notify.describe_error(exc, 'telegram')}")
        if not chat:
            return _back("Chat nenalezen – pošli svému botovi v Telegramu libovolnou zprávu a zkus to znovu. "
                         "Když to nepomůže (bota čte i jiný program), zjisti chat ID v Telegramu u @userinfobot "
                         "a vepiš ho ručně.")
        db.set_setting("notify_tg_token", token)
        db.set_setting("notify_tg_chat", chat)
        svc.notifier.last_error = None   # nový token a chat: stará chyba se týkala jiného nastavení
        old_channel = notify.load_settings(db).channel
        if old_channel == "ntfy":
            # fungující ntfy se vedlejším efektem hledání chatu nepřepíná
            return _back(f"Chat nalezen ({chat}). Upozornění teď chodí přes ntfy – pro přepnutí "
                         "na Telegram vyber kanál Telegram, zadej heslo a ulož.")
        if not old_channel:
            # kdo hledá chat, chce Telegram: kanál zapnout hned (heslo už ověřeno výše)
            db.set_setting("notify_channel", "telegram")
            svc.notifier.mark_current()   # starší upozornění už neposílat
        return _back(f"Chat nalezen ({chat}) a upozornění přes Telegram zapnuta – "
                     "klikni na „Poslat zkušební upozornění“.")

    @app.post("/settings/notify/show-topic", response_class=HTMLResponse)
    def notify_show_topic(request: Request, gui_password: str = Form("")):
        # celé téma = kdo ho zná, dostává všechna upozornění (i SMS) - proto jen s heslem
        err = check_password(request, gui_password)
        if err:
            return _back(f"Téma se nezobrazilo: {err}")
        url = db.get_setting("notify_ntfy_url") or ""
        from html import escape
        return HTMLResponse("<!doctype html><meta charset='utf-8'><title>Téma ntfy · Hlídač</title>"
                            "<link rel='stylesheet' href='/static/app.css'><main style='max-width:640px;margin:40px auto'>"
                            "<h1>Téma ntfy</h1><p>V aplikaci ntfy se přihlas k odběru tohoto tématu:</p>"
                            f"<p class='mono' style='font-size:16px;word-break:break-all'>{escape(url) or '–'}</p>"
                            "<p class='small muted'>Kdo téma zná, dostává všechna upozornění Hlídače. Nikomu ho neposílej."
                            "</p><p><a class='btn' href='/mobil#notify'>Zpět na Upozornění do mobilu</a></p></main>",
                            headers={"Cache-Control": "no-store"})

    @app.post("/settings/notify/new-topic")
    def notify_new_topic(request: Request, gui_password: str = Form("")):
        err = check_password(request, gui_password)
        if err:
            return _back(f"Téma se nezměnilo: {err} Nové téma ntfy chce heslo do Hlídače.")
        db.set_setting("notify_ntfy_url", notify.new_ntfy_url())
        return _back("Vytvořeno nové téma ntfy – v aplikaci ntfy se přihlas k novému")

    list_lock = threading.Lock()   # jen jedna aktualizace / přepnutí seznamů najednou

    def _run_list_update(source_id: int):
        errors = []
        try:
            with db.session() as conn:
                ids = ([source_id] if source_id else
                       [r[0] for r in conn.execute("SELECT id FROM list_sources WHERE enabled=1")])
            for sid in ids:
                _, err = update_source(db, sid)
                if err:
                    errors.append(err)
            with db.session() as conn:
                n = svc.categorizer.load_lists(conn)
            changed = recategorize_all(db, svc.categorizer)
            list_job["message"] = (f"Hotovo: {n} domén v seznamech, překategorizováno {changed}."
                                   + (f" Chyby: {len(errors)}" if errors else ""))
        except Exception:
            log.exception("Aktualizace seznamů selhala")
            list_job["message"] = "Aktualizace seznamů selhala – podrobnosti v hlidac.log."
        finally:
            list_job["running"] = False
            list_lock.release()

    def _run_list_toggle():
        try:
            with db.session() as conn:
                svc.categorizer.load_lists(conn)
            changed = recategorize_all(db, svc.categorizer)
            list_job["message"] = f"Hotovo: překategorizováno {changed} domén."
        except Exception:
            log.exception("Přepočet kategorií selhal")
            list_job["message"] = "Přepočet kategorií selhal – podrobnosti v hlidac.log."
        finally:
            list_job["running"] = False
            list_lock.release()

    def _start_list_job(target, args, message) -> bool:
        """Spustí úlohu se seznamy na pozadí, jen když žádná jiná neběží. Zámek uvolňuje
        úloha sama; když se vlákno nepodaří spustit, uvolní se hned (jinak by zůstal navždy)."""
        if not list_lock.acquire(blocking=False):
            return False
        try:
            list_job["running"] = True
            list_job["message"] = message
            threading.Thread(target=target, args=args, daemon=True).start()
        except BaseException:
            list_job["running"] = False
            list_lock.release()
            raise
        return True

    BUSY = "Právě běží aktualizace nebo přepočet seznamů, zkus to za chvíli."

    def _lists_busy():
        return zpet("/settings", "lists", BUSY)

    @app.post("/settings/lists/update")
    def lists_update(source_id: int = Form(0)):
        if not _start_list_job(_run_list_update, (source_id,), "Stahuji seznamy…"):
            return _lists_busy()
        return zpet("/settings", "lists")          # zpráva o průběhu je u seznamů (stránka Blokování)

    def _run_oui_update():
        from .. import oui
        try:
            list_job["message"] = oui.update(db)
        except Exception as exc:
            log.warning("Aktualizace databáze výrobců selhala: %s", exc)
            list_job["message"] = "Databázi výrobců se nepodařilo stáhnout – podrobnosti v hlidac.log."
        finally:
            list_job["running"] = False
            list_lock.release()

    @app.post("/settings/oui/update")
    def oui_update():
        if not _start_list_job(_run_oui_update, (), "Stahuji databázi výrobců…"):
            return zpet("/settings", "oui", BUSY)
        return RedirectResponse("/settings", status_code=303)   # nahoru: tam je zpráva o průběhu

    @app.post("/settings/lists/{source_id}/toggle")
    def lists_toggle(source_id: int):
        # nejdřív zámek, pak změna: přepnutí během jiné úlohy by se jinak tiše ztratilo
        # (GUI by ukazovalo seznam vypnutý, ale kategorie by se podle něj dál počítaly)
        if not list_lock.acquire(blocking=False):
            return _lists_busy()
        try:
            with db.session() as conn:
                conn.execute("UPDATE list_sources SET enabled=1-enabled WHERE id=?", (source_id,))
            list_job["running"] = True
            list_job["message"] = "Přepočítávám kategorie…"
            threading.Thread(target=_run_list_toggle, daemon=True).start()
        except BaseException:
            list_job["running"] = False
            list_lock.release()
            raise
        return zpet("/settings", "lists")

    @app.post("/settings/scan")
    def scan_now():
        svc.discovery.scan_now()
        return zpet("/settings", "stav-hlidace", "Sken sítě spuštěn")     # 1.24.0: oddíl Stav na /stav

    # ------------------------------------------------------------------ přístup pro Hub (1.31.0)
    @app.post("/settings/hub/token")
    def hub_token_new(request: Request, password: str = Form("")):
        """Nový token pro Hub. Zobrazí se jen v téhle odpovědi (ne přes přesměrování, ať se
        nedostane do adresy, historie prohlížeče ani logu) a uložený je jen jeho otisk."""
        err = check_password(request, password)
        if err:
            return zpet("/settings", "hub", f"Token se nevytvořil: {err} Zadej heslo do Hlídače.")
        resp = render(request, "hub_token.html", token=hubtoken.generate(db))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/settings/hub/revoke")
    def hub_token_revoke(request: Request, password: str = Form("")):
        err = check_password(request, password)
        if err:
            return zpet("/settings", "hub", f"Token se nezrušil: {err} Zadej heslo do Hlídače.")
        hubtoken.revoke(db)
        return zpet("/settings", "hub", "Token Hubu je zrušen, Hub už Hlídač číst nemůže.")

    @app.post("/settings/hub/ip")
    def hub_token_ip(ip: str = Form("")):
        ip = ip.strip()
        parsed = hubtoken.parse_ip(ip) if ip else ""
        if parsed is None:
            return zpet("/settings", "hub", "Adresa není platná (příklad: 192.168.1.50).")
        db.set_setting(hubtoken.KEY_IP, parsed)
        return zpet("/settings", "hub", "Token se bude přijímat jen z adresy " + parsed + "." if parsed
                    else "Token se přijímá z celé domácí sítě.")

    @app.post("/settings/password")
    def change_password(request: Request, old: str = Form(...), new: str = Form(...)):
        from urllib.parse import quote
        if len(new) < 8:
            return RedirectResponse("/settings?msg=Heslo+nezměněno+(nové+je+kratší+než+8+znaků)", status_code=303)
        err = check_password(request, old)
        if err:
            return RedirectResponse("/settings?msg=" + quote(f"Heslo nezměněno: {err}"), status_code=303)
        db.set_setting("password_hash", hash_password(new))
        if db.get_setting(backup.S_COPY_KEY):   # kopie na flashku se dál šifruje novým heslem
            try:
                db.set_setting(backup.S_COPY_KEY, sifra.derive_key_blob(new).hex())
            except Exception as e:      # noqa: BLE001
                log.warning("Klíč pro kopii záloh nešlo obnovit: %s", type(e).__name__)
                db.set_setting(backup.S_COPY_KEY, "")
        if zaloha_pc.active(db):                # stahování na PC se dál šifruje novým heslem
            try:
                zaloha_pc.rekey(db, new)
            except Exception as e:      # noqa: BLE001 - klíč nesedí k heslu, takže se nevydá nic
                log.warning("Klíč pro zálohu na PC nešlo obnovit: %s", type(e).__name__)
        sessions.drop_others(request.session.get("sid"))  # ostatní zařízení se musí přihlásit znovu
        return RedirectResponse("/settings?msg=Heslo+změněno+(ostatní+zařízení+byla+odhlášena)",
                                status_code=303)
