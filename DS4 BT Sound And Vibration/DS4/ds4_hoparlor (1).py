"""DS4 Hoparlör: Windows sesini Bluetooth ile bağlı DualShock 4'e gönderir."""
import queue
import threading
import tkinter as tk
from tkinter import ttk

import ds4


def diagnose():
    """Görülen oyun kollarını anlatan metin (seri numarası içermez)."""
    try:
        import hid
        devices = hid.enumerate()
        lines = [f"HID aygıtı sayısı: {len(devices)}"]
        shown = 0
        for d in devices:
            vid, pid = d["vendor_id"], d["product_id"]
            name = d.get("product_string") or ""
            gamepad = d.get("usage_page") == 1 and d.get("usage") in (4, 5)
            if vid != ds4.SONY and not gamepad and "controller" not in name.lower():
                continue
            shown += 1
            path = d["path"].decode(errors="ignore").lower()
            lines += ["", f"- Ad: {name!r}",
                      f"  VID:PID = {vid:04X}:{pid:04X}   bus_type = {d.get('bus_type')}",
                      f"  Bluetooth yolu: {'evet' if '00001124' in path else 'hayır'}",
                      "  Tanınan DS4 kimliği: "
                      + ("evet" if vid == ds4.SONY and pid in ds4.PIDS else "hayır")]
        if not shown:
            lines += ["", "Hiç oyun kolu görünmüyor."]
        lines += ["", f"Kullanılabilir kol sayısı: {len(ds4.find_controllers())}"]
        return "\n".join(lines)
    except Exception as exc:
        return f"Tanı sırasında hata: {type(exc).__name__}: {exc}"


class App:
    def __init__(self, root):
        self.root = root
        self.streamer = None
        self.errors = queue.Queue()
        self.controllers, self.loopbacks = [], []
        root.title("DS4 Hoparlör")
        root.resizable(False, False)
        f = ttk.Frame(root, padding=14)
        f.grid()

        def label(row, text):
            ttk.Label(f, text=text).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 10))

        def combo(row, text, values=()):
            label(row, text)
            c = ttk.Combobox(f, state="readonly", width=46, values=list(values))
            c.grid(row=row, column=1, sticky="we", pady=4)
            return c

        self.pad = combo(0, "Kol")
        self.src = combo(1, "Yakalanacak ses")
        self.out = combo(2, "Koldaki çıkış", ["Hoparlör", "3.5 mm kulaklık girişi"])
        self.mode = combo(3, "Uyumluluk modu", ds4.MODES)
        self.out.current(0)
        self.mode.current(0)

        label(4, "Kol ses seviyesi (%)")
        self.volume = tk.Scale(f, from_=0, to=100, orient="horizontal", length=300)
        self.volume.set(70)
        self.volume.grid(row=4, column=1, sticky="we")
        label(5, "Yükseltme (%)")
        self.gain = tk.Scale(f, from_=0, to=300, orient="horizontal", length=300)
        self.gain.set(100)
        self.gain.grid(row=5, column=1, sticky="we")

        self.shared = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="Steam / DS4Windows ile birlikte kullan",
                        variable=self.shared).grid(row=6, column=0, columnspan=2,
                                                   sticky="w", pady=(8, 0))

        self.rumble_on = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Sese duyarlı titreşim (bas seslerde motorlar çalışır)",
                        variable=self.rumble_on).grid(row=7, column=0, columnspan=2, sticky="w")
        label(8, "Titreşim gücü (%)")
        self.strength = tk.Scale(f, from_=0, to=100, orient="horizontal", length=300)
        self.strength.set(60)
        self.strength.grid(row=8, column=1, sticky="we")
        label(9, "Bas eşiği (%)")
        self.threshold = tk.Scale(f, from_=1, to=40, orient="horizontal", length=300)
        self.threshold.set(10)
        self.threshold.grid(row=9, column=1, sticky="we")

        row = ttk.Frame(f)
        row.grid(row=10, column=0, columnspan=2, pady=(12, 6))
        self.start_btn = ttk.Button(row, text="Başlat", command=lambda: self.start(False))
        self.test_btn = ttk.Button(row, text="Test sesi", command=lambda: self.start(True))
        self.stop_btn = ttk.Button(row, text="Durdur", command=self.stop)
        self.scan_btn = ttk.Button(row, text="Yenile", command=self.refresh)
        self.diag_btn = ttk.Button(row, text="Tanı", command=self.show_diagnosis)
        for b in (self.start_btn, self.test_btn, self.stop_btn, self.scan_btn,
                  self.diag_btn):
            b.pack(side="left", padx=4)
        self.rumble_btn = ttk.Button(f, text="Titreşim testi", command=self.rumble_test)
        self.rumble_btn.grid(row=12, column=0, columnspan=2, pady=(8, 0))
        self.messages = queue.Queue()
        self.status = ttk.Label(f, text="", wraplength=450)
        self.status.grid(row=11, column=0, columnspan=2, sticky="w")

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()
        self.tick()

    def refresh(self):
        try:
            self.controllers = ds4.find_controllers()
            default, self.loopbacks = ds4.list_loopbacks()
        except Exception as exc:
            self.status["text"] = f"Hata: {exc}"
            return
        self.pad["values"] = [f"{i + 1}. {n}" for i, (n, _) in enumerate(self.controllers)]
        self.src["values"] = [n for _, n in self.loopbacks]
        if self.controllers:
            self.pad.current(0)
        else:
            self.pad.set("")
        if self.loopbacks:
            ids = [i for i, _ in self.loopbacks]
            self.src.current(ids.index(default) if default in ids else 0)
        else:
            self.src.set("")
        self.status["text"] = ("Hazır." if self.controllers else
                               "Kol bulunamadı. Bluetooth ile eşleştirip Yenile'ye bas.")

    def show_diagnosis(self):
        report = diagnose()
        win = tk.Toplevel(self.root)
        win.title("Tanı")
        box = tk.Text(win, width=60, height=22)
        box.insert("1.0", report)
        box.configure(state="disabled")
        box.pack(padx=10, pady=10)

        def copy():
            win.clipboard_clear()
            win.clipboard_append(report)
            button["text"] = "Kopyalandı"

        button = ttk.Button(win, text="Kopyala", command=copy)
        button.pack(pady=(0, 10))

    def rumble_test(self):
        self.stop()
        if self.pad.current() < 0:
            self.status["text"] = "Önce kolu Bluetooth ile bağlayıp Yenile'ye bas."
            return
        path = self.controllers[self.pad.current()][1]
        buttons = (self.start_btn, self.test_btn, self.rumble_btn)
        for b in buttons:
            b.state(["disabled"])

        def work():
            try:
                ds4.rumble_test(path, self.messages.put)
            except Exception as exc:
                self.messages.put(f"Hata: {exc}")
            self.messages.put(None)

        self.test_buttons = buttons
        threading.Thread(target=work, daemon=True).start()

    def start(self, test):
        self.stop()
        if self.pad.current() < 0:
            self.status["text"] = "Önce kolu Bluetooth ile bağlayıp Yenile'ye bas."
            return
        if not test and self.src.current() < 0:
            self.status["text"] = "Yakalanacak ses aygıtı seçilmedi."
            return
        source = None if test else self.loopbacks[self.src.current()][0]
        self.streamer = ds4.Streamer(self.controllers[self.pad.current()][1], source,
                                     self.errors.put)
        self.apply()
        self.streamer.start()
        self.status["text"] = "Test sesi gönderiliyor..." if test else "Ses kola gönderiliyor."

    def apply(self):
        s = self.streamer
        if s:
            s.volume = int(self.volume.get())
            s.gain = self.gain.get() / 100
            s.target = ds4.OUT_SPEAKER if self.out.current() == 0 else ds4.OUT_JACK
            s.mode = self.mode.get()
            s.shared = self.shared.get()
            s.rumble_on = self.rumble_on.get()
            s.rumble_strength = self.strength.get() / 100
            s.rumble_threshold = self.threshold.get() / 100

    def tick(self):
        self.apply()
        while not self.messages.empty():
            message = self.messages.get()
            if message is None:
                for b in self.test_buttons:
                    b.state(["!disabled"])
            else:
                self.status["text"] = message
        if not self.errors.empty():
            self.status["text"] = f"Hata: {self.errors.get()}"
        self.root.after(100, self.tick)

    def stop(self):
        if self.streamer:
            self.streamer.stop()
            self.streamer = None
            self.status["text"] = "Durduruldu."

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    App(window)
    window.mainloop()
