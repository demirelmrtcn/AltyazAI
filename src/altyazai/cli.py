"""Komut satırı: altyazai [indir KAYNAK... | canli | gui]"""
import argparse
import sys
from dataclasses import replace

from .config import Config


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="altyazai", description="İngilizce videolara Türkçe altyazı.")
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("indir", help="Link, oynatma listesi ya da yerel dosyaya Türkçe altyazı ekle")
    d.add_argument("sources", nargs="+", metavar="KAYNAK", help="video/liste/kanal bağlantısı ya da yerel video dosyası")
    d.add_argument("--provider", choices=["ollama", "anthropic"])
    d.add_argument("--model", help="çeviri modeli")
    d.add_argument("--out", help="çıktı klasörü")
    d.add_argument("--cookies-file", help="Tarayıcıdan dışa aktarılmış cookies.txt (Netscape biçimi)")
    d.add_argument("--cookies-browser", help="YouTube bot engeli için çerezlerin okunacağı tarayıcı (chrome, edge, firefox, safari, brave)")
    d.add_argument("--ozetsiz", action="store_true", help="bölüm ve özet çıkarma")
    sub.add_parser("canli", help="Ekrandaki videoya canlı Türkçe altyazı")
    sub.add_parser("gui", help="Arayüzü aç")
    args = p.parse_args()
    cfg = Config.load()

    if args.cmd == "indir":
        if args.provider:
            cfg = replace(cfg, provider=args.provider)
        if args.model:
            cfg = replace(cfg, **{"anthropic_model" if cfg.provider == "anthropic" else "ollama_model": args.model})
        if args.out:
            cfg = replace(cfg, out_dir=args.out)
        if args.cookies_file:
            cfg = replace(cfg, cookies_file=args.cookies_file)
        if args.ozetsiz:
            cfg = replace(cfg, insights=False)
        if args.cookies_browser:
            cfg = replace(cfg, cookies_browser=args.cookies_browser)
        from . import library
        from .pipeline import expand, preflight, record_id, run
        try:
            preflight(cfg)
        except RuntimeError as e:
            sys.exit(f"Hata: {e}")
        items, ok, fail = [], 0, 0
        for src in args.sources:
            try:
                items += expand(src, cfg)
            except RuntimeError as e:
                print(f"Hata ({src}): {e}", file=sys.stderr)
                fail += 1
        for i, item in enumerate(items, 1):
            print(f"\n[{i}/{len(items)}] {item.title}")
            try:
                print("Çıktı:", run(item.source, cfg))
                rec = library.load(record_id(item.source))
                if rec and rec.get("status") == "ok":
                    print("\nÖzet:", rec["summary"])
                    for c in rec["chapters"]:
                        print(f"  {int(c['start']) // 60:02d}:{int(c['start']) % 60:02d}  {c['title']}")
                ok += 1
            except Exception as e:  # biri patlasa da kuyruk sürer
                print(f"Hata ({item.title}): {e}", file=sys.stderr)
                fail += 1
        print(f"\nBitti: {ok} başarılı, {fail} başarısız")
        sys.exit(1 if fail else 0)
    elif args.cmd == "canli":
        from .live import run_live
        run_live(cfg)
    else:
        from .gui import main as gui_main
        gui_main()


if __name__ == "__main__":
    main()
