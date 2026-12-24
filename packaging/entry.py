import multiprocessing

from altyazai.gui import main

multiprocessing.freeze_support()  # paketli macOS'ta yardımcı süreç (resource_tracker) uygulamayı yeniden açmasın
main()
