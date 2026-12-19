"""Pocket XR's control panel on the Deck's own screen, made for touch, in Pocket XR's "Light on glass" tokens
(look.py): smoked cards with a hairline rim, one accent, Inter, red only for Quit. A child of the app.

It reads the app's state as JSON lines on stdin and writes what the user taps as JSON lines on stdout.
"""
import json
import os
import queue
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from pocketxr.look import TK as C  # noqa: E402
from pocketxr.i18n import N_, tr  # noqa: E402
from pocketxr.text import ui_font  # noqa: E402
from pocketxr import sendlogs  # noqa: E402

FONT, MEDIUM = ui_font(), ui_font(medium=True)  # Inter, or Noto Sans CJK in Korean, Japanese and Chinese
W = 440
DRAG_PX = 8  # a press that moves further than this scrolls the panel and is not a tap
# Set while a press is scrolling the panel: its release then taps nothing (Panel._press and _drag).
dragging = {"on": False}


def send(cmd, value=None):
    sys.stdout.write(json.dumps({"cmd": cmd, "value": value}) + "\n")
    sys.stdout.flush()


def fitted(font, text, max_w, smallest=7):
    """The font, its size stepped down until text fits in max_w pixels (some languages run longer than English)."""
    family, size = font[0], font[1]
    while size > smallest and tkfont.Font(family=family, size=size).measure(text) > max_w:
        size -= 1
    return (family, size) + tuple(font[2:])


def rounded(cv, x0, y0, x1, y1, r, **kw):
    """A rounded rectangle on a canvas, as one smooth polygon."""
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
           x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, splinesteps=12, **kw)


class Button(tk.Canvas):
    """A rounded button: glass at rest, lighter on hover, accent when pressed or selected."""

    def __init__(self, parent, text, command, height=44, width=None, bg=C["card"], font=(MEDIUM, 12), kind="normal",
                 radius=12):
        super().__init__(parent, height=height, width=width or 10, bg=bg, highlightthickness=0, bd=0)
        self.text, self.command, self.kind, self.radius, self.font = text, command, kind, radius, font
        self.selected = False
        self.enabled = True
        self.hover = False
        self.pressed = False
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._release)

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.draw()

    def _release(self, e):
        fire = self.pressed and self.enabled and not dragging["on"]
        self._set(pressed=False)
        if fire and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.command()

    def set(self, selected=None, enabled=None):
        changed = False
        if selected is not None and selected != self.selected:
            self.selected, changed = selected, True
        if enabled is not None and enabled != self.enabled:
            self.enabled, changed = enabled, True
        if changed:
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        if self.kind == "danger":
            fill = "#3A1A1C" if (self.pressed or self.hover) else C["card"]
            rim, ink = C["danger"], C["danger"]
        elif self.selected:
            fill, rim, ink = C["accent"], C["accent"], "#FFFFFF"
        elif self.pressed and self.enabled:
            fill, rim, ink = C["accent_deep"], C["accent"], "#FFFFFF"
        elif self.hover and self.enabled:
            fill, rim, ink = C["hover"], C["rim_focus"], C["ink"]
        else:
            fill, rim, ink = C["raised"], C["rim"], C["ink"] if self.enabled else C["ink3"]
        rounded(self, 1, 1, w - 1, h - 1, self.radius, fill=fill, outline=rim, width=1)
        self.create_text(w / 2, h / 2, text=self.text, fill=ink, font=fitted(self.font, self.text, w - 10))


class Switch(tk.Canvas):
    """A row with a title, a line under it, and a switch; the whole row toggles."""

    def __init__(self, parent, title, sub, command, bg=C["card"]):
        super().__init__(parent, height=44, bg=bg, highlightthickness=0, bd=0)
        self.title, self.sub, self.command = title, sub, command
        self.on = False
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<ButtonRelease-1>", lambda e: dragging["on"] or self.command(not self.on))

    def set(self, on):
        if on != self.on:
            self.on = on
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        tw, th = 46, 26
        room = w - 14 - tw - 14 - 10
        self.create_text(14, 14, text=self.title, anchor="w", fill=C["ink"], font=fitted((FONT, 11), self.title, room))
        self.create_text(14, 31, text=self.sub, anchor="w", fill=C["ink2"], font=fitted((FONT, 8), self.sub, room, 6))
        x0, y0 = w - 14 - tw, (h - th) / 2
        rounded(self, x0, y0, x0 + tw, y0 + th, th / 2, fill=C["accent"] if self.on else "#33363D", outline="")
        k = x0 + tw - th / 2 if self.on else x0 + th / 2
        self.create_oval(k - th / 2 + 3, y0 + 3, k + th / 2 - 3, y0 + th - 3, fill="#F5F5F6", outline="")


class Stepper(tk.Canvas):
    """A row with a title, a line under it, and its value between a minus and a plus button, as Switch's row."""

    def __init__(self, parent, title, sub, command, bg=C["card"]):
        super().__init__(parent, height=44, bg=bg, highlightthickness=0, bd=0)
        self.title, self.sub = title, sub
        self.value = ""
        self.minus = Button(self, "\u2212", lambda: command(-1), height=30, width=36, font=(MEDIUM, 12), radius=10)
        self.plus = Button(self, "+", lambda: command(1), height=30, width=36, font=(MEDIUM, 12), radius=10)
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, value):
        if value != self.value:
            self.value = value
            self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        bw, vw = 36, 50
        x_plus = w - 14 - bw
        x_minus = x_plus - vw - bw
        room = x_minus - 14 - 10
        self.create_text(14, 14, text=self.title, anchor="w", fill=C["ink"], font=fitted((FONT, 11), self.title, room))
        self.create_text(14, 31, text=self.sub, anchor="w", fill=C["ink2"], font=fitted((FONT, 8), self.sub, room, 6))
        self.create_text(x_minus + bw + vw / 2, h / 2, text=self.value, fill=C["ink"], font=(FONT, 11))
        self.create_window(x_minus, h / 2, window=self.minus, anchor="w")
        self.create_window(x_plus, h / 2, window=self.plus, anchor="w")


class Card(tk.Canvas):
    """A section: a small caps title above a rounded card that holds a frame."""

    def __init__(self, parent, title):
        self.title = title
        self.wrap = tk.Frame(parent, bg=C["page"])
        self.wrap.pack(fill="x", padx=12, pady=(0, 2))
        tk.Label(self.wrap, text=title.upper(), bg=C["page"], fg=C["ink3"], font=(MEDIUM, 8)).pack(anchor="w", padx=4,
                                                                                                    pady=(2, 2))
        super().__init__(self.wrap, bg=C["page"], highlightthickness=0, bd=0, height=10)
        self.pack(fill="x")
        self.body = tk.Frame(self, bg=C["card"])
        self.win = self.create_window(6, 6, window=self.body, anchor="nw")
        self.bind("<Configure>", self._fit)
        self.body.bind("<Configure>", self._fit)

    def _fit(self, _e=None):
        w = self.winfo_width()
        h = self.body.winfo_reqheight() + 12
        self.itemconfigure(self.win, width=max(10, w - 12))
        if int(self.cget("height")) != h:
            self.configure(height=h)
        self.delete("bg")
        rounded(self, 1, 1, w - 1, h - 1, 14, fill=C["card"], outline=C["rim"], width=1, tags="bg")
        self.tag_lower("bg")


class Panel:
    def __init__(self, root):
        self.root = root
        root.title("Pocket XR")
        root.configure(bg=C["page"])
        sh = root.winfo_screenheight()
        h = max(560, min(720, sh - 80))
        root.geometry(f"{W}x{h}+834+0")
        root.minsize(380, 520)
        try:
            if len(sys.argv) > 1:
                self.icon = tk.PhotoImage(file=sys.argv[1])
                root.iconphoto(True, self.icon)
            else:
                self.icon = None
        except tk.TclError:
            self.icon = None
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.inbox = queue.Queue()

        # Quit first, at the bottom, so it is always on screen whatever the panel's height.
        quit_row = tk.Frame(root, bg=C["page"])
        quit_row.pack(side="bottom", fill="x", padx=12, pady=(2, 8))
        Button(quit_row, tr("Quit and put the glasses back"), self.quit, height=40, bg=C["page"], kind="danger",
               radius=20).pack(fill="x")

        # Send logs to Mike, as on Android: a zip with personal details taken out, then an email the user sends.
        logs = tk.Frame(root, bg=C["page"])
        logs.pack(side="bottom", fill="x", padx=12, pady=(2, 2))
        self.logs_button = Button(logs, tr(sendlogs.BUTTON), self.send_logs, height=30, bg=C["page"],
                                  font=(FONT, 9), radius=10)
        self.logs_button.pack(fill="x")
        self.logs_line = tk.Label(logs, text=tr(sendlogs.EXPLAIN), bg=C["page"], fg=C["ink3"], font=(FONT, 7),
                                  justify="left", anchor="w", wraplength=W - 36)
        self.logs_line.pack(fill="x", padx=4, pady=(2, 0))

        # Everything between the title and Send logs scrolls (wheel, trackpad, or a drag on the touch screen): the panel
        # is taller than its window on a Deck, and its lower rows were hidden behind Send logs.
        self._scroll_area(root)
        page = self.content

        head = tk.Frame(root, bg=C["page"])
        head.pack(fill="x", padx=16, pady=(8, 2), before=self.scroller)
        if self.icon is not None:
            self.small_icon = self.icon.subsample(max(1, self.icon.width() // 32))
            tk.Label(head, image=self.small_icon, bg=C["page"]).pack(side="left", padx=(0, 10))
        titles = tk.Frame(head, bg=C["page"])
        titles.pack(side="left", fill="x", expand=True)
        tk.Label(titles, text="Pocket XR", bg=C["page"], fg=C["ink"], font=(MEDIUM, 17)).pack(anchor="w")
        self.status = tk.Label(titles, text=tr("Starting..."), bg=C["page"], fg=C["ink2"], font=(FONT, 10), anchor="w",
                               justify="left", wraplength=W - 90)
        self.status.pack(anchor="w", fill="x")

        self.view = self.segment(tr("View"), [("3dof", tr("Window in space")), ("steady", tr("Steady 6DoF"))], "view")
        self.source = self.segment(tr("Show"), [("deck", tr("Deck screen")), ("apps", tr("App windows"))], "source")
        self.view_wrap = self.view["3dof"].card_wrap
        self.source_wrap = self.source["deck"].card_wrap
        self.view_shown = True

        sp = Card(page, tr("Space"))
        row = tk.Frame(sp.body, bg=C["card"])
        row.pack(fill="x", padx=4, pady=(4, 2))
        self.space_buttons = {}
        for i, (label, cmd) in enumerate(((tr("Launcher"), "launcher"), (tr("Control Center"), "cc"), ("PC VR", "pcvr"),
                                          ("Show a PC", "pc_screen"))):
            # four in a row in the Window in front row's smaller type, so "Control Center" fits and the panel keeps its
            # height (two rows hid the back buttons' guide behind Quit)
            b = Button(row, label, lambda c=cmd: send(c), height=38, font=(FONT, 10), radius=10)
            b.grid(row=0, column=i, sticky="ew", padx=3)
            row.columnconfigure(i, weight=1)
            self.space_buttons[cmd] = b
        # Show a PC is for the glasses on this Deck; a phone's glasses reach this Deck from the phone (pocketxr/host)
        tk.Label(sp.body, text="Show a PC: another computer in the glasses plugged into this Deck. "
                               "Glasses on a phone open PC screens from the phone.",
                 bg=C["card"], fg=C["ink3"], font=(FONT, 7), anchor="w", justify="left", wraplength=W - 50
                 ).pack(fill="x", padx=7, pady=(0, 3))
        # Record, Share layouts and Import layouts. The layouts go as a file in Downloads, for Pocket XR on a phone or
        # another Deck (the layouts themselves are in the Control Center).
        lr = tk.Frame(sp.body, bg=C["card"])
        lr.pack(fill="x", padx=4, pady=(0, 2))
        # Record shares this row since Show a PC joined the one above (five in a row did not fit)
        pair = ((tr("Record"), "record"), (tr("Share layouts"), "share_layouts"), (tr("Import layouts"), "import_layouts"))
        for i, (label, cmd) in enumerate(pair):
            b = Button(lr, label, lambda c=cmd: send(c), height=30, font=(FONT, 9), radius=10)
            b.grid(row=0, column=i, sticky="ew", padx=3)
            lr.columnconfigure(i, weight=1)
            self.space_buttons[cmd] = b
        self.switches = {}
        for key, title, sub in (("sbs_3d", N_("3D side by side"), N_("Each eye its own view: windows at a real depth")),
                                ("window_depth", N_("Depth between windows"),
                                 N_("The Deck screen in 3D: each window a little behind the one in front")),
                                ("snap", N_("Snap windows together"), N_("Line up and dock as you move them")),
                                ("locked", N_("Lock screens"), N_("Nothing moves or resizes; clicks still work")),
                                ("cursor_follows_head", N_("Cursor follows head"), N_("Off: the cursor stays in the room")),
                                ("deck_too", N_("Deck screen with the app windows"),
                                 N_("The Deck's own screen as one more window beside them")),
                                ("readability", N_("Readability"),
                                 N_("The Deck screen alone, 30 degrees wide: sharper text"))):
            s = Switch(sp.body, tr(title), tr(sub), lambda on, k=key: send(k, on))
            s.pack(fill="x", padx=2)
            self.switches[key] = s
        # How much depth between windows (windowdepth.py), under its switch while that is on.
        self.depth_amount = Stepper(sp.body, tr("How much depth"), tr("How far apart the windows are drawn."),
                                    lambda step: send("window_depth_amount", step))
        # Text size, as Pocket XR for Mac's: for the PC screens a phone streams from this computer (readability.py)
        self.text_size = Stepper(sp.body, tr("Text size"), tr("Larger, still sharp, on the PC screens your phone shows."),
                                 lambda step: send("text_size", step))
        self.text_size.pack(fill="x", padx=2)
        # How many of this computer's screens a phone can open as its PC screens (pocketxr/host/screens.py), 1 to 6.
        # English only for now, as the PC screens' other lines.
        self.host_screens = Stepper(sp.body, "PC screens for a phone", "How many of this computer's screens a phone "
                                    "can open: 3 at first, up to 6.", lambda step: send("host_screens", step))
        self.host_screens.pack(fill="x", padx=2)
        self.viture = Switch(sp.body, tr("VITURE head tracking"), tr("Experimental on models other than the Beast"),
                             lambda on: send("viture", on))
        # XR Linux Driver's pose over its OpenTrack UDP output (xrdriver.py): VITURE glasses with no HID interface
        # of their own (the Luma Ultra), shown only for them.
        self.xrdriver = Switch(sp.body, tr("XR Linux Driver head tracking"),
                               tr("Pose from its OpenTrack UDP output, up to 1000 a second"),
                               lambda on: send("xrdriver", on))
        # The head's place from that pose (its 6DoF position): on at first, off gives 3DoF only (the view turns
        # as you look around but does not move as you lean or step).
        self.sixdof = Switch(sp.body, tr("Head position (6DoF)"),
                             tr("Windows stay in the room as you lean and step"),
                             lambda on: send("sixdof", on))

        win = Card(page, tr("Window in front"))
        wr = tk.Frame(win.body, bg=C["card"])
        wr.pack(fill="x", padx=4, pady=4)
        self.adjust = {}
        for c_, (label, cmd, val) in enumerate(((N_("Recentre"), "recentre", None), (N_("Smaller"), "size", -1),
                                                 (N_("Bigger"), "size", 1), (N_("Nearer"), "distance", -1),
                                                 (N_("Further"), "distance", 1))):
            b = Button(wr, tr(label), lambda c=cmd, v=val: send(c, v), height=36, font=(FONT, 10), radius=10)
            b.grid(row=0, column=c_, sticky="ew", padx=2)
            wr.columnconfigure(c_, weight=1)
            self.adjust[label] = b
        # Steady mode only: the space between the screens on the glasses' flat canvas
        self.gap = Stepper(win.body, tr("Screen gap"), tr("The space between screens in Steady mode."),
                           lambda step: send("steady_gap", step))

        self.message = tk.Label(root, text="", bg=C["page"], fg=C["accent"], font=(FONT, 10), justify="left",
                                anchor="w", wraplength=W - 36)

        keys = tk.Frame(page, bg=C["page"])
        keys.pack(fill="x", padx=16, pady=(2, 8))
        tk.Label(keys, text=tr("Back buttons").upper(), bg=C["page"], fg=C["ink3"], font=(MEDIUM, 9)).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 3))
        rows = (("L4", tr("Recentre"), tr("hold: switch view")), ("R4", tr("Next app"), tr("hold: Deck / apps")),
                ("L5", tr("Launcher"), tr("hold: lock screens")), ("R5", tr("Control Center"), tr("hold: adjust all")))
        for i, (k, tap, hold) in enumerate(rows):
            r, c_ = divmod(i, 2)
            cell = tk.Frame(keys, bg=C["page"])
            cell.grid(row=1 + r, column=c_, sticky="w", padx=(0, 14), pady=2)
            chip = tk.Canvas(cell, width=30, height=22, bg=C["page"], highlightthickness=0)
            rounded(chip, 1, 1, 29, 21, 7, fill=C["raised"], outline=C["rim_focus"])
            chip.create_text(15, 11, text=k, fill=C["ink"], font=(MEDIUM, 9))
            chip.pack(side="left", padx=(0, 6))
            t = tk.Frame(cell, bg=C["page"])
            t.pack(side="left")
            tk.Label(t, text=tap, bg=C["page"], fg=C["ink"], font=(FONT, 10)).pack(anchor="w")
            tk.Label(t, text=hold, bg=C["page"], fg=C["ink3"], font=(FONT, 8)).pack(anchor="w")
        keys.columnconfigure(0, weight=1)
        keys.columnconfigure(1, weight=1)
        # The message line sits under the scrolling part, above Send logs, and only takes room when there is
        # something to say.
        self.quit_row = quit_row

        threading.Thread(target=self.reader, daemon=True).start()
        root.after(100, self.poll)

    # ---- the scrolling part ----

    def _scroll_area(self, root):
        """A canvas between the title and Send logs that holds the cards and the back buttons' guide, with a thin bar
        on the right that shows where you are when not everything fits."""
        area = tk.Frame(root, bg=C["page"])
        area.pack(fill="both", expand=True)
        self.scroller = area
        self.bar = tk.Canvas(area, width=6, bg=C["page"], highlightthickness=0, bd=0)
        self.bar.pack(side="right", fill="y", padx=(0, 3))
        self.canvas = tk.Canvas(area, bg=C["page"], highlightthickness=0, bd=0, height=100)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=C["page"])
        self.content_win = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.content.bind("<Configure>", lambda e: self._fit_content())
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfigure(self.content_win, width=e.width),
                                                   self._fit_content()))
        root.bind_all("<MouseWheel>", lambda e: self._wheel(-1 if e.delta > 0 else 1, e))
        root.bind_all("<Button-4>", lambda e: self._wheel(-1, e))
        root.bind_all("<Button-5>", lambda e: self._wheel(1, e))
        root.bind_all("<ButtonPress-1>", self._press, add="+")
        root.bind_all("<B1-Motion>", self._drag, add="+")
        self.press = None

    def _fit_content(self):
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), self.content.winfo_reqheight()))
        self._draw_bar()

    def _fits(self):
        return self.content.winfo_reqheight() <= self.canvas.winfo_height()

    def _inside(self, widget):
        w = widget
        while w is not None:
            if w is self.canvas:
                return True
            w = getattr(w, "master", None)
        return False

    def _wheel(self, step, e):
        if self._fits() or not self._inside(e.widget):
            return
        self.canvas.yview_scroll(step * 3, "units")
        self._draw_bar()

    def _press(self, e):
        dragging["on"] = False
        self.press = (e.y_root, self.canvas.canvasy(0)) if self._inside(e.widget) and not self._fits() else None

    def _drag(self, e):
        if self.press is None:
            return
        y0, top = self.press
        if not dragging["on"] and abs(e.y_root - y0) <= DRAG_PX:
            return
        if not dragging["on"]:
            dragging["on"] = True
            if isinstance(e.widget, Button):  # the button under the finger lets go without tapping
                e.widget._set(pressed=False, hover=False)
        total = max(1, self.content.winfo_reqheight())
        self.canvas.yview_moveto(max(0.0, top - (e.y_root - y0)) / total)
        self._draw_bar()

    def scroll_to(self, widget):
        """Scrolls so [widget] (inside the scrolling part) is in view."""
        self.root.update_idletasks()
        y = widget.winfo_rooty() - self.content.winfo_rooty()
        top, h = self.canvas.canvasy(0), self.canvas.winfo_height()
        if y < top or y + widget.winfo_height() > top + h:
            self.canvas.yview_moveto(max(0, y - 8) / max(1, self.content.winfo_reqheight()))
            self._draw_bar()

    def _draw_bar(self):
        self.bar.delete("all")
        h = self.bar.winfo_height()
        if self._fits() or h < 10:
            return
        a, b = self.canvas.yview()
        rounded(self.bar, 0, a * h, 6, max(a * h + 20, b * h), 3, fill=C["rim_focus"], outline="")

    def segment(self, title, options, cmd):
        card = Card(self.content, title)
        row = tk.Frame(card.body, bg=C["card"])
        row.pack(fill="x", padx=4, pady=4)
        out = {}
        for i, (key, label) in enumerate(options):
            b = Button(row, label, lambda k=key: send(cmd, k), height=38)
            b.grid(row=0, column=i, sticky="ew", padx=4)
            row.columnconfigure(i, weight=1)
            setattr(b, "card_wrap", card.wrap)
            out[key] = b
        return out

    def reader(self):
        for line in sys.stdin:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                pass
        self.inbox.put({"exit": True})

    def poll(self):
        try:
            while True:
                msg = self.inbox.get_nowait()
                if msg.get("exit"):
                    self.root.destroy()
                    return
                if "logs_line" in msg:
                    self.logs_line.configure(text=msg["logs_line"])
                    self.logs_button.set(enabled=True)
                    continue
                self.show(msg)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def show(self, st):
        # The View segment only where the glasses can also hold Steady 6DoF themselves (Aura, One + Eye): with
        # other glasses Steady is never usable, so pick nothing between and keep only "Window in space".
        want_view = bool(st.get("steady_ok")) or st.get("view") == "steady"
        if want_view and not self.view_shown:
            self.view_wrap.pack(fill="x", padx=12, pady=(0, 2), before=self.source_wrap)
            self.view_shown = True
        elif not want_view and self.view_shown:
            self.view_wrap.pack_forget()
            self.view_shown = False
        for k, b in self.view.items():
            b.set(selected=st.get("view") == k)
        self.view["steady"].set(enabled=st.get("steady_ok", False) or st.get("view") == "steady")
        for k, b in self.source.items():
            b.set(selected=st.get("source") == k)
        on = bool(st.get("pcvr"))
        b = self.space_buttons["pcvr"]
        label = tr("Leave PC VR") if on else "PC VR"
        if b.text != label:
            b.text = label
            b.draw()
        b.set(selected=on)
        rec = bool(st.get("recording"))
        b = self.space_buttons["record"]
        label = tr("Stop recording") if rec else tr("Record")
        if b.text != label:
            b.text = label
            b.draw()
        b.set(selected=rec)
        for k, s in self.switches.items():
            s.set(bool(st.get(k, k in ("cursor_follows_head", "sbs_3d"))))
        if st.get("window_depth"):
            if not self.depth_amount.winfo_ismapped():
                self.depth_amount.pack(fill="x", padx=2, after=self.switches["window_depth"])
            self.depth_amount.set(f"{round(st.get('window_depth_amount', 0.5) * 100)}%")
        else:
            self.depth_amount.pack_forget()
        ts = st.get("text_scale", 100)
        self.text_size.set(tr("Standard") if ts == 100 else f"{ts}%")
        self.host_screens.set(str(st.get("host_screens", 3)))
        flat = st.get("flat", False)
        for k in ("Nearer", "Further"):
            self.adjust[k].set(enabled=not flat)
        if flat:
            if not self.gap.winfo_ismapped():
                self.gap.pack(fill="x", padx=2)
            self.gap.set(f"{st.get('steady_gap_px', 40)} px")
        elif self.gap.winfo_ismapped():
            self.gap.pack_forget()
        if st.get("viture"):
            if not self.viture.winfo_ismapped():
                self.viture.pack(fill="x", padx=2)
            self.viture.title = st.get("viture_label") or tr("VITURE head tracking")
            self.viture.set(st.get("viture_on", False))
        elif self.viture.winfo_ismapped():
            self.viture.pack_forget()
        if st.get("xrdriver"):
            if not self.xrdriver.winfo_ismapped():
                self.xrdriver.pack(fill="x", padx=2)
            self.xrdriver.set(st.get("xrdriver_on", False))
        elif self.xrdriver.winfo_ismapped():
            self.xrdriver.pack_forget()
        if st.get("sixdof"):
            if not self.sixdof.winfo_ismapped():
                self.sixdof.pack(fill="x", padx=2)
            self.sixdof.set(st.get("sixdof_on", False))
        elif self.sixdof.winfo_ismapped():
            self.sixdof.pack_forget()
        status = st.get("status", "")
        if self.status.cget("text") != status:
            self.status.configure(text=status)
        msg = st.get("message", "")
        if self.message.cget("text") != msg:
            self.message.configure(text=msg)
            if msg and not self.message.winfo_ismapped():
                self.message.pack(side="bottom", fill="x", padx=18, pady=(0, 2), before=self.scroller)
            elif not msg and self.message.winfo_ismapped():
                self.message.pack_forget()

    def send_logs(self):
        if not self.logs_button.enabled:
            return
        self.logs_button.set(enabled=False)
        self.logs_line.configure(text=tr(sendlogs.GETTING_READY), fg=C["accent"])

        def work():
            try:
                line = sendlogs.send()
            except OSError as e:
                line = tr(sendlogs.COULD_NOT, error=e)
            self.inbox.put({"logs_line": line})

        threading.Thread(target=work, daemon=True).start()

    def quit(self):
        send("quit")
        self.message.configure(text=tr("Putting your glasses back..."))


def main():
    root = tk.Tk()
    Panel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
