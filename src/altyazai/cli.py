"""Komut satırı: altyazai [indir URL | canli | gui]"""
import argparse
import sys
from dataclasses import replace

from .config import Config


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="altyazai", description="İngilizce videolara Türkçe altyazı.")
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("indir", help="Linkteki videoyu Türkçe altyazılı indir")
    d.add_argument("url")
    d.add_argument("--provider", choices=["ollama", "anthropic"])
    d.add_argument("--model", help="çeviri modeli")
    d.add_argument("--out", help="çıktı klasörü")
    d.add_argument("--cookies-file", help="Tarayıcıdan dışa aktarılmış cookies.txt (Netscape biçimi)")
    d.add_argument("--cookies-browser", help="YouTube bot engeli için çerezlerin okunacağı tarayıcı (chrome, edge, firefox, safari, brave)")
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
        if args.cookies_browser:
            cfg = replace(cfg, cookies_browser=args.cookies_browser)
        from .pipeline import run
        print("Çıktı:", run(args.url, cfg))
    elif args.cmd == "canli":
        from .live import run_live
        run_live(cfg)
    else:
        from .gui import main as gui_main
        gui_main()


if __name__ == "__main__":
    main()
