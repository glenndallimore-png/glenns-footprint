"""fp_app.py - Glenn's Footprint (crypto only, Binance USDT-perp, live).
Live aggTrades -> footprint candles. Two views (toggle): Clusters (heatmap) / Numbers (bidxask).
Highlights: diagonal imbalance (>=Imb%) and stacked imbalance zones (3+ in a row).
Per-candle delta footer, candle structure, current price, countdown, live LED.
Run with the bot venv pythonw.
"""
import time, threading, sys
try:
    import winsound
except ImportError:
    winsound = None
import numpy as np
import tkinter as tk
from tkinter import ttk
import matplotlib; matplotlib.use("TkAgg")

# Per-monitor DPI awareness. The laptop panel runs at 100% scaling and the MSI
# portable at 125%. Without this, Tk renders at whichever monitor's scale the
# window launched on and Windows bitmap-stretches it when dragged to the other,
# which softens the dense footprint numbers. Must run before any Tk window is
# created, so it lives here at import time rather than inside App.__init__.
try:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor aware
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()         # older Windows fallback
except Exception:
    pass
import matplotlib.transforms as mtransforms
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.collections import PatchCollection
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import fp_core as core
import zones

BG="#0a0e1a"; AX="#0f1526"; GRID="#1d2740"; FG="#c7d0e0"
UP="#26a69a"; DN="#ef5350"; BULL="#39d98a"; BEAR="#ff5d6c"
STACKB="#39d98a"; STACKR="#ff5d6c"; POCC="#ffffff"; PRICEC="#F5A623"
# --- absorption ------------------------------------------------------------
# A candle where a lot traded and price went nowhere: someone is soaking up
# everything thrown at them. Thresholds picked by testing 865 real HYPE 5m
# candles (3 days) - 2.0x volume with 0.70x range fires roughly twice a day,
# which is rare enough to be worth looking at. Judged against a ROLLING median
# of the previous 40 candles, not a fixed average: using a long fixed baseline
# makes ordinary candles in a quiet stretch look like absorption.
# It says a fight happened at that price. It does NOT say who won.
ABSORBC="#b388ff"; ABS_LOOK=40; ABS_VOL=2.0; ABS_RNG=0.70
ALERTC="#ffd23f"      # first-touch flash
SETUP_LBL={"stacked-imb":"stk-imb","poc-stack":"POC-stk","hvn":"HVN"}
# --- in-candle volume profile ---------------------------------------------
# A horizontal bar per price row: LENGTH is total volume traded at that price,
# COLOUR is the sign of delta there. Cell shading already encodes volume, but
# eyes judge bar length far better than they judge opacity, so this is what
# makes "most of the trade happened here, almost none there" readable at a
# glance. Length and colour are deliberately independent - a long red bar is a
# price where a lot traded and sellers were the aggressors.
PROF_POS="#29b6f6"; PROF_NEG="#ef5350"
LED_LIVE="#27d07a"; LED_WAIT="#F5A623"; LED_DEAD="#ef5350"; LED_OFF="#3a4660"
IV_SECS={"1m":60,"3m":180,"5m":300,"15m":900}

def fmtv(x):
    if x>=100000: return f"{x/1000:.0f}k"
    if x>=10000: return f"{x/1000:.1f}k"
    if x>=1000: return f"{x/1000:.2f}k"
    if x>=10: return f"{x:.0f}"
    if x>=1: return f"{x:.1f}"
    return f"{x:.2f}"

class App:
    def __init__(self, root):
        self.root=root; root.title("Glenn's Footprint - live (Binance perp + Hyperliquid xyz)"); root.configure(bg=BG)
        self._dark_titlebar()
        self.symbol=(core.norm_symbol(sys.argv[1]) if len(sys.argv) > 1 else "HYPEUSDT"); self.interval="5m"; self.minutes=60; self.rowmode="auto"
        self.ratio=3.0; self.view="atas"; self.show_or=True; self._or_cache=(None,0.0,None); self._or_busy=False; self.all_symbols=[]
        self.tracker=zones.ZoneTracker(); self.show_setups=True
        self.store=core.FootStore(interval_sec=IV_SECS[self.interval])
        self.autofit=True; self._drawn=False
        self._build_controls(); self._build_chart()
        threading.Thread(target=self._load_symbols, daemon=True).start()
        self.reseed()
        threading.Thread(target=self._poll_loop, daemon=True).start()
        self._schedule()

    def _dark_titlebar(self):
        """Windows 10/11: switch the native title bar to dark mode."""
        def apply():
            try:
                import ctypes
                self.root.update_idletasks()
                hwnd=ctypes.windll.user32.GetParent(self.root.winfo_id())
                v=ctypes.c_int(1)
                for attr in (20, 19):
                    if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))==0:
                        break
                self.root.withdraw(); self.root.deiconify()
            except Exception: pass
        self.root.after(50, apply)

    def _build_controls(self):
        bar=tk.Frame(self.root,bg=BG); bar.pack(side=tk.TOP,fill=tk.X,padx=8,pady=6)
        def lab(t): tk.Label(bar,text=t,bg=BG,fg=FG).pack(side=tk.LEFT,padx=(10,3))
        lab("Symbol")
        self.cb_sym=ttk.Combobox(bar,width=12,values=["xyz:XYZ100","xyz:SP500","BTCUSDT","SOLUSDT","HYPEUSDT","ETHUSDT","XRPUSDT"]); self.cb_sym.set(self.symbol); self.cb_sym.pack(side=tk.LEFT)
        self.cb_sym.bind("<KeyRelease>", self._filter_symbols)
        self.cb_sym.bind("<Button-1>", self._sym_click)
        self.cb_sym.bind("<Down>", self._ac_down)
        self.cb_sym.bind("<Return>", self._ac_enter)
        self.cb_sym.bind("<Escape>", lambda e: self._ac_hide())
        self._ac=None
        lab("TF")
        self.cb_tf=ttk.Combobox(bar,width=5,values=["1m","3m","5m","15m"]); self.cb_tf.set(self.interval); self.cb_tf.pack(side=tk.LEFT)
        lab("Mins")
        self.cb_min=ttk.Combobox(bar,width=5,values=["15","30","60","120"]); self.cb_min.set("60"); self.cb_min.pack(side=tk.LEFT)
        lab("Row")
        self.cb_row=ttk.Combobox(bar,width=6,values=["fine","auto","coarse"]); self.cb_row.set("auto"); self.cb_row.pack(side=tk.LEFT)
        tk.Button(bar,text="Apply",command=self.on_apply,bg=GRID,fg=FG,relief=tk.FLAT,padx=8).pack(side=tk.LEFT,padx=8)
        lab("Imb%")
        self.cb_imb=ttk.Combobox(bar,width=5,values=["150","200","300","400"]); self.cb_imb.set("300"); self.cb_imb.pack(side=tk.LEFT)
        self.cb_imb.bind("<<ComboboxSelected>>", lambda e:self._set_ratio())
        self.btn_view=tk.Button(bar,text="View: atas",command=self.toggle_view,bg=GRID,fg=FG,relief=tk.FLAT,padx=8); self.btn_view.pack(side=tk.LEFT,padx=(10,4))
        self.btn_fit=tk.Button(bar,text="Auto-fit: ON",command=self.toggle_fit,bg=GRID,fg=FG,relief=tk.FLAT,padx=8); self.btn_fit.pack(side=tk.LEFT,padx=4)
        self.audio_on=False
        self.btn_audio=tk.Button(bar,text="\U0001f507 absorb alert",command=self.toggle_audio,bg=GRID,fg=FG,relief=tk.FLAT,padx=8)
        self.btn_audio.pack(side=tk.LEFT,padx=4)
        self.show_prof=True
        self.btn_prof=tk.Button(bar,text="profile: ON",command=self.toggle_prof,bg=GRID,fg=FG,relief=tk.FLAT,padx=8)
        self.btn_prof.pack(side=tk.LEFT,padx=4)
        self.btn_setups=tk.Button(bar,text="setups: ON",command=self.toggle_setups,bg=GRID,fg=ALERTC,relief=tk.FLAT,padx=8)
        self.btn_setups.pack(side=tk.LEFT,padx=4)
        self.btn_or=tk.Button(bar,text="OR: ON",command=self.toggle_or,bg="#5a2a3a",fg=FG,relief=tk.FLAT,padx=8)
        self.btn_or.pack(side=tk.LEFT,padx=4)
        tk.Button(bar,text="? guide",command=self.open_guide,bg=GRID,fg=PRICEC,relief=tk.FLAT,padx=8).pack(side=tk.LEFT,padx=4)
        nav=tk.Frame(bar, bg=BG); nav.pack(side=tk.RIGHT)
        self.btn_zoom=tk.Button(nav, text="\u2b1a zoom", command=self._nav_zoom, bg=GRID, fg=FG, relief=tk.FLAT, padx=8); self.btn_zoom.pack(side=tk.RIGHT, padx=2)
        self.btn_pan=tk.Button(nav, text="\u270b pan", command=self._nav_pan, bg=GRID, fg=FG, relief=tk.FLAT, padx=8); self.btn_pan.pack(side=tk.RIGHT, padx=2)
        tk.Button(nav, text="\u2302 reset", command=self._nav_home, bg=GRID, fg=FG, relief=tk.FLAT, padx=8).pack(side=tk.RIGHT, padx=2)
        tk.Button(nav, text="\U0001f4be png", command=self._nav_save, bg=GRID, fg=FG, relief=tk.FLAT, padx=8).pack(side=tk.RIGHT, padx=2)
        sb=tk.Frame(self.root,bg=BG); sb.pack(side=tk.BOTTOM,fill=tk.X)
        self.led=tk.Label(sb,text="\u25cf",bg=BG,fg=LED_OFF,font=("Segoe UI",12)); self.led.pack(side=tk.LEFT,padx=(12,3))
        self.status=tk.Label(sb,text="starting...",bg=BG,fg=FG,anchor="w"); self.status.pack(side=tk.LEFT,fill=tk.X,expand=True,padx=(0,10),pady=3)

    def _build_chart(self):
        frame=tk.Frame(self.root,bg=BG); frame.pack(side=tk.TOP,fill=tk.BOTH,expand=True)
        self.fig=Figure(figsize=(13,7),facecolor=BG)
        gs=self.fig.add_gridspec(3,1,height_ratios=[5.4,1.0,0.8],hspace=0.05)
        self.ax=self.fig.add_subplot(gs[0],facecolor=AX)
        self.ax_cvd=self.fig.add_subplot(gs[1],facecolor=AX,sharex=self.ax)
        self.ax_st=self.fig.add_subplot(gs[2],facecolor=AX,sharex=self.ax)
        self.canvas=FigureCanvasTkAgg(self.fig,master=frame)
        self.canvas.get_tk_widget().pack(side=tk.TOP,fill=tk.BOTH,expand=True)
        self.toolbar=NavigationToolbar2Tk(self.canvas,frame); self.toolbar.update()
        self.toolbar.pack_forget()   # stock grey strip hidden; dark buttons live in the top bar
        self.canvas.mpl_connect("button_release_event",self._on_user_view)
        self.canvas.mpl_connect("scroll_event",self._on_scroll)

    def _load_symbols(self):
        try:
            syms=core.list_perp_symbols()
            if syms:
                self.all_symbols=syms
                self.root.after(0, lambda: self.cb_sym.config(values=syms))
        except Exception:
            pass

    def _sym_click(self, event):
        def sel():
            try:
                self.cb_sym.selection_range(0, tk.END)
                self.cb_sym.icursor(tk.END)
            except Exception: pass
        self.root.after(1, sel)

    def _ac_show(self, matches):
        if self._ac is None:
            self._ac=tk.Listbox(self.root, bg=AX, fg=FG, selectbackground="#7a5c00",
                                selectforeground="#ffffff", relief=tk.FLAT,
                                highlightthickness=1, highlightbackground=GRID,
                                font=("Segoe UI",9), activestyle="none")
            self._ac.bind("<ButtonRelease-1>", self._ac_pick)
            self._ac.bind("<Return>", self._ac_pick)
            self._ac.bind("<Escape>", lambda e: self._ac_hide())
        self._ac.delete(0, tk.END)
        for m in matches[:12]: self._ac.insert(tk.END, m)
        x=self.cb_sym.winfo_rootx()-self.root.winfo_rootx()
        y=self.cb_sym.winfo_rooty()-self.root.winfo_rooty()+self.cb_sym.winfo_height()
        h=min(len(matches),12)
        self._ac.place(x=x, y=y, width=max(self.cb_sym.winfo_width(),150), height=h*19+4)
        self._ac.lift()

    def _ac_hide(self):
        if self._ac is not None: self._ac.place_forget()

    def _ac_down(self, event):
        if self._ac is not None and self._ac.winfo_ismapped():
            self._ac.focus_set(); self._ac.selection_clear(0, tk.END)
            self._ac.selection_set(0); self._ac.activate(0)
            return "break"

    def _ac_enter(self, event):
        if self._ac is not None and self._ac.winfo_ismapped() and self._ac.size()>0:
            self.cb_sym.set(self._ac.get(0)); self._ac_hide(); self.on_apply()
            return "break"
        self.on_apply(); return "break"

    def _ac_pick(self, event):
        try:
            sel=self._ac.get(self._ac.curselection()[0])
            self.cb_sym.set(sel); self._ac_hide(); self.on_apply()
        except Exception: pass

    def _filter_symbols(self, event):
        if event.keysym in ("Return","Tab","Escape","Up","Down","Left","Right"): return
        if not self.all_symbols: return
        typed=self.cb_sym.get().upper().strip()
        if not typed:
            self._ac_hide(); return
        matches=[s for s in self.all_symbols if s.upper().startswith(typed)]
        matches+=[s for s in self.all_symbols if typed in s.upper() and not s.upper().startswith(typed)]
        if matches: self._ac_show(matches)
        else: self._ac_hide()

    def _set_ratio(self):
        try: self.ratio=float(self.cb_imb.get())/100.0
        except: self.ratio=3.0

    def _nav_home(self):
        try:
            m=str(getattr(self.toolbar,"mode",""))
            if "pan" in m: self.toolbar.pan()
            elif "zoom" in m: self.toolbar.zoom()
        except Exception: pass
        self.autofit=True; self.btn_fit.config(text="Auto-fit: ON"); self._drawn=False
        self._nav_hl(); self.redraw()

    def _nav_pan(self):
        try: self.toolbar.pan()
        except Exception: pass
        self._nav_hl()

    def _nav_zoom(self):
        try: self.toolbar.zoom()
        except Exception: pass
        self._nav_hl()

    def _nav_save(self):
        try: self.toolbar.save_figure()
        except Exception: pass

    def _nav_hl(self):
        m=str(getattr(self.toolbar,"mode",""))
        self.btn_pan.config(bg=("#7a5c00" if "pan" in m else GRID))
        self.btn_zoom.config(bg=("#7a5c00" if "zoom" in m else GRID))

    def open_guide(self):
        """Open footprint-guide.html in the default browser.

        Kept as a sibling file rather than embedded in this script so the guide
        can be edited without touching the app. Resolved relative to __file__ so
        it works whatever directory the app is launched from.
        """
        import os, webbrowser
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "footprint-guide.html")
        if os.path.exists(p):
            webbrowser.open("file:///" + p.replace("\\", "/"))
        else:
            try:
                from tkinter import messagebox
                messagebox.showinfo("Guide missing",
                                    "footprint-guide.html was not found next to fp_app.py")
            except Exception:
                print("guide not found:", p)

    def toggle_prof(self):
        self.show_prof = not self.show_prof
        self.btn_prof.config(text=("profile: ON" if self.show_prof else "profile: OFF"))
        self._drawn=False

    def toggle_setups(self):
        self.show_setups = not self.show_setups
        self.btn_setups.config(text=("setups: ON" if self.show_setups else "setups: OFF"),
                               fg=(ALERTC if self.show_setups else FG))
        self._drawn=False

    def _setup_beep(self):
        """First-touch chirp -- descending, distinct from the absorb alert."""
        if not getattr(self, "audio_on", False) or winsound is None:
            return
        def _play():
            try:
                winsound.Beep(1568, 110); winsound.Beep(1047, 150)
            except Exception:
                pass
        threading.Thread(target=_play, daemon=True).start()

    def toggle_audio(self):
        self.audio_on = not self.audio_on
        self.btn_audio.config(text=("\U0001f514 absorb alert" if self.audio_on else "\U0001f507 absorb alert"),
                              fg=(ABSORBC if self.audio_on else FG))

    def _absorb_beep(self):
        """Two-tone chirp on a new absorption candle.

        Threaded so a 200ms blocking Beep never stalls the redraw loop, and
        deliberately distinct from anything Whale Watch plays so the two tools
        cannot be confused by ear.
        """
        if not self.audio_on or winsound is None:
            return
        def _play():
            try:
                winsound.Beep(880, 120)
                winsound.Beep(1320, 160)
            except Exception:
                pass
        threading.Thread(target=_play, daemon=True).start()

    def toggle_or(self):
        self.show_or=not self.show_or
        self.btn_or.config(text="OR: ON" if self.show_or else "OR: off", bg=("#5a2a3a" if self.show_or else GRID))

    def _or_levels(self):
        """Cached opening range for the current symbol; refreshed in the background every 60 s."""
        sym, at, val = self._or_cache
        if (sym != self.symbol or time.time() - at > 60) and not self._or_busy:
            self._or_busy=True
            want=self.symbol
            def go():
                try:
                    v=core.or_levels(want)
                    self._or_cache=(want, time.time(), v)
                except Exception:
                    self._or_cache=(want, time.time(), None)
                finally:
                    self._or_busy=False
            threading.Thread(target=go, daemon=True).start()
        return val if sym == self.symbol else None

    def toggle_fit(self):
        self.autofit=not self.autofit
        self.btn_fit.config(text="Auto-fit: ON" if self.autofit else "Auto-fit: OFF")

    def toggle_view(self):
        self.view={"atas":"clusters","clusters":"numbers","numbers":"atas"}.get(self.view,"atas")
        self.btn_view.config(text=f"View: {self.view}")

    def _on_user_view(self,event):
        if getattr(self.toolbar,"mode","") and event.inaxes is not None and self.autofit:
            self.autofit=False; self.btn_fit.config(text="Auto-fit: OFF")

    def _on_scroll(self,event):
        if event.inaxes!=self.ax or event.xdata is None or event.ydata is None: return
        base=1.2
        scale=(1.0/base) if (event.button=="up") else base
        xl=self.ax.get_xlim(); yl=self.ax.get_ylim()
        xd=event.xdata; yd=event.ydata
        self.ax.set_xlim((xd-(xd-xl[0])*scale, xd+(xl[1]-xd)*scale))
        self.ax.set_ylim((yd-(yd-yl[0])*scale, yd+(yl[1]-yd)*scale))
        if self.autofit:
            self.autofit=False; self.btn_fit.config(text="Auto-fit: OFF")
        self._drawn=True
        self.canvas.draw_idle()

    def on_apply(self):
        self._ac_hide()
        sym=core.norm_symbol(self.cb_sym.get())
        if self.all_symbols and sym not in self.all_symbols:
            self.status.config(text="unknown symbol: "+sym+" - type part of a name to search"); return
        self.symbol=sym; self.interval=self.cb_tf.get().strip()
        try: self.minutes=int(self.cb_min.get())
        except: self.minutes=60
        self.rowmode=self.cb_row.get().strip(); self._set_ratio()
        self.autofit=True; self.btn_fit.config(text="Auto-fit: ON"); self._drawn=False
        self.reseed()

    def _step_for(self, sample_price):
        base=core.round_step(sample_price)
        if core.is_hl(self.symbol) and sample_price > 1000: base=round(base/4,10)   # indices: 2.5-point rows on XYZ100
        if self.rowmode=="fine": return round(base*0.5,10)
        if self.rowmode=="coarse": return round(base*2,10)
        return base

    def reseed(self):
        ivs=IV_SECS.get(self.interval,300)
        # probe a price to fix the step, so rows are stable
        self.status.config(text=f"seeding {self.symbol} {self.interval} {self.minutes}m..."); self.led.config(fg=LED_WAIT)
        def go():
            try:
                old=getattr(self, "store", None)
                if old is not None and hasattr(old, "close"): old.close()
                probe=core.FootStore(interval_sec=ivs)
                probe.seed(self.symbol, minutes=1)
                _,_,_,lp,_=probe.snapshot(); probe.close()
                step=self._step_for(lp if lp else 100.0)
                # xyz markets have no history to reload, so keep far more candles in memory
                # (900 x 5m = 75 hours, enough to run from Saturday through to Monday's open)
                self.store=core.FootStore(interval_sec=ivs, step=step, max_candles=(900 if core.is_hl(self.symbol) else 160))
                self.store.seed(self.symbol, minutes=self.minutes)
            except Exception as e:
                self.root.after(0, lambda: self.status.config(text=f"seed error: {e}"))
        threading.Thread(target=go, daemon=True).start()

    def _poll_loop(self):
        while True:
            try: self.store.poll_once(self.symbol)
            except Exception: 
                try: self.store.connected=False
                except: pass
            time.sleep(1.5)

    def _countdown(self,last_t0_ms):
        secs=IV_SECS.get(self.interval,300); close=int(last_t0_ms)+secs*1000
        rem=int(round(close/1000-time.time()))
        if rem<0: rem=0
        if rem>=3600: return f"{rem//3600}h{(rem%3600)//60:02d}m"
        if rem>=60: return f"{rem//60}m{rem%60:02d}s"
        return f"{rem}s"

    def redraw(self):
        _t_draw=time.perf_counter()
        try:
            cands,conn,lu,lp,step=self.store.snapshot()
            _all_n=len(cands)
            if len(cands)>300: cands=cands[-300:]   # recent 300 candles (25 h on 5m) are plenty to draw and scan
            keep=(not self.autofit) and self._drawn
            if keep: cxl=self.ax.get_xlim(); cyl=self.ax.get_ylim()
            self.ax.clear(); self.ax.set_facecolor(AX)
            for _a in (self.ax_cvd, self.ax_st):
                _a.clear(); _a.set_facecolor(AX)
                for _sp in _a.spines.values(): _sp.set_color(GRID)
                _a.tick_params(colors=FG, labelsize=7)
            for s in self.ax.spines.values(): s.set_color(GRID)
            self.ax.tick_params(colors=FG,labelsize=8)
            if not cands or step<=0:
                self.status.config(text="waiting for data..."); self.led.config(fg=LED_WAIT); self.canvas.draw_idle(); return
            n=len(cands)
            # absorption scan: rolling-median comparison, see ABS_* above
            absorb=set()
            if n > ABS_LOOK:
                _vols=[sum(bv+av for bv,av in c["rows"].values()) for c in cands]
                _rngs=[c["h"]-c["l"] for c in cands]
                for _i in range(ABS_LOOK, n):
                    _wv=sorted(_vols[_i-ABS_LOOK:_i]); _wr=sorted(_rngs[_i-ABS_LOOK:_i])
                    _mv=_wv[len(_wv)//2]; _mr=_wr[len(_wr)//2]
                    if _mv>0 and _mr>0 and _vols[_i]>=_mv*ABS_VOL and _rngs[_i]<=_mr*ABS_RNG:
                        absorb.add(_i)
                # Chime once per candle, and only for candles that have closed.
                # The redraw loop runs several times a second and the newest
                # candle is still forming, so keying on t0 and skipping the live
                # bar is what stops it firing repeatedly on the same event.
                _seen=getattr(self,"_absorb_seen",None)
                if _seen is None: _seen=self._absorb_seen=set()
                for _i in absorb:
                    if _i == n-1: continue          # still forming
                    _t0=cands[_i]["t0"]
                    if _t0 not in _seen:
                        _seen.add(_t0)
                        if getattr(self,"_absorb_primed",False):
                            self._absorb_beep()
                self._absorb_primed=True            # stay silent on first draw
                if len(_seen)>500: self._absorb_seen=set(list(_seen)[-200:])
            # Follow the tape after a pan or zoom. Holding the x-limits absolutely
            # fixed meant new candles marched off the right edge and the view had
            # to be dragged by hand. Anchoring on the timestamp of the previously
            # newest candle gives the number of columns the data has moved, and
            # shifting the limits by that keeps the user's zoom width and offset
            # while still tracking price. Works whether candles were appended or
            # the ring buffer dropped old ones from the left.
            if keep:
                prev_t = getattr(self, "_last_newest_t", None)
                if prev_t is not None:
                    idx_prev = next((i for i, c in enumerate(cands) if c["t0"] == prev_t), None)
                    if idx_prev is not None:
                        shift = (n - 1) - idx_prev
                        if shift:
                            cxl = (cxl[0] + shift, cxl[1] + shift)
            self._last_newest_t = cands[-1]["t0"]
            FIT_N=22   # fit to the action: the last ~22 candles fill the width, so the numbers are readable
            xlim=cxl if keep else (n-max(8, min(n, FIT_N))-0.5, n)
            _fi=[i for i in range(n) if i>=xlim[0]-0.5] or list(range(n))
            lo=min(cands[i]["l"] for i in _fi); hi=max(cands[i]["h"] for i in _fi); pad=(hi-lo)*0.04 or step
            ylim=cyl if keep else (lo-pad,hi+(hi-lo)*0.10+step)
            x0v,x1v=xlim
            vis_idx=[i for i in range(n) if (i>=x0v-1 and i<=x1v+1)]
            # heatmap normalisation over visible cells
            maxv=1e-9; _maxtot=1e-9
            for i in vis_idx:
                for (bv,av) in cands[i]["rows"].values():
                    if bv>maxv: maxv=bv
                    if av>maxv: maxv=av
                    if bv+av>_maxtot: _maxtot=bv+av
            numbers = (self.view=="numbers")
            atas = (self.view=="atas")
            show_text = (numbers or atas) and (len(vis_idx)<=30)
            cell_patches=[]; cell_colors=[]
            try:
                _hpx=self.ax.get_window_extent().height; _wpx=self.ax.get_window_extent().width
                _rowpx=_hpx/max((ylim[1]-ylim[0])/step,1); _colpx=_wpx/max(xlim[1]-xlim[0],1)
                _fs=max(5.5, min(11.0, _rowpx*0.55, _colpx*0.09))
            except Exception:
                _fs=6
            prof_patches=[]; prof_colors=[]
            edge_patches=[]
            half=0.40
            # Gap between blocks = 1.0 - 2*half. At half=0.46 that was only 0.08
            # and the chart read as one continuous mass; 0.40 gives 0.20, so each
            # candle is visibly its own block. Everything that frames a candle is
            # derived from `half` below rather than hardcoded, so changing this
            # one number respaces the whole chart consistently.
            box=half+0.02          # POC / stacked-imbalance outlines
            colw=half+0.06         # absorption column tint
            base_a = 0.12 if numbers else 0.18
            span_a = 0.55 if numbers else 0.82
            for i in vis_idx:
                c=cands[i]; rows=c["rows"]
                bull,bear=core.imbalances(rows,step,self.ratio)
                bset=set(bull); rset=set(bear)
                for lvl,(bv,av) in rows.items():
                    y0=lvl-step/2.0
                    if atas:
                        # ATAS-style cell: one block per price row, colour = who won that row
                        # (ask > bid green, bid > ask red), strength = how much traded there
                        _tv=bv+av
                        _aa=0.07+0.70*min(_tv/_maxtot,1.0) if _maxtot>0 else 0.1
                        cell_patches.append(Rectangle((i-half,y0+step*0.04),2*half,step*0.92))
                        cell_colors.append((*_hex(UP if av>=bv else DN),_aa))
                    else:
                        # bid (left half)
                        ab=base_a+span_a*min(bv/maxv,1.0)
                        cell_patches.append(Rectangle((i-half,y0),half,step)); cell_colors.append((*_hex(DN),ab))
                        # ask (right half)
                        aa=base_a+span_a*min(av/maxv,1.0)
                        cell_patches.append(Rectangle((i,y0),half,step)); cell_colors.append((*_hex(UP),aa))
                    # in-candle volume profile: a thin bar along the bottom of
                    # the row, length by total volume, colour by delta sign.
                    # Kept to a fifth of the row height so it reads as a scale
                    # underneath the cells rather than competing with them.
                    if self.show_prof and _maxtot>0 and not atas:
                        _tot=bv+av
                        if _tot>0:
                            _w=(2*half)*min(_tot/_maxtot,1.0)
                            prof_patches.append(Rectangle((i-half,y0),_w,step*0.20))
                            prof_colors.append((*_hex(PROF_POS if (av-bv)>=0 else PROF_NEG),0.85))
                    # imbalance edges
                    if lvl in bset:
                        edge_patches.append(Rectangle((i,y0),half,step))
                    if lvl in rset:
                        edge_patches.append(Rectangle((i-half,y0),half,step))
                # stacked imbalance zones (the key levels)
                for (a,b,cnt) in core.stacks(bull,step):
                    self.ax.add_patch(Rectangle((i-box,a-step/2),2*box,(b-a)+step, fill=False, edgecolor=STACKB, linewidth=1.6, zorder=6))
                for (a,b,cnt) in core.stacks(bear,step):
                    self.ax.add_patch(Rectangle((i-box,a-step/2),2*box,(b-a)+step, fill=False, edgecolor=STACKR, linewidth=1.6, zorder=6))
                # point of control: the price level with the most volume traded
                # (bid+ask) inside this candle. POCC was defined but never drawn
                # until 1 Aug 2026. Two or more POCs lining up at the same price
                # across consecutive candles is the level worth watching.
                if rows:
                    _poc = max(rows.items(), key=lambda kv: kv[1][0]+kv[1][1])[0]
                    # translucent fill + bright outline so it reads at a glance
                    # against the coloured cells. Deliberately NOT the same gold
                    # as the price line, which made it invisible on first attempt.
                    self.ax.add_patch(Rectangle((i-box,_poc-step/2),2*box,step,
                        facecolor=POCC, alpha=0.13, edgecolor="none", zorder=6.5))
                    self.ax.add_patch(Rectangle((i-box,_poc-step/2),2*box,step,
                        fill=False, edgecolor=POCC, linewidth=2.0, zorder=7))
                # faint candle structure
                self.ax.plot([i,i],[c["l"],c["h"]],color=GRID,linewidth=0.6,alpha=0.7,zorder=2)
                # Candle drawn beside the cells, in the gap between this block
                # and the previous one. The footprint shows volume and delta
                # but not whether the bar actually closed up or down, which you
                # otherwise have to infer from the footer. Wick thin, body
                # thick, coloured by direction - so the cells stay the subject
                # and this reads as a margin note.
                _x = i - half - 0.035
                _up = c["c"] >= c["o"]
                _ccol = BULL if _up else BEAR
                self.ax.plot([_x,_x],[c["l"],c["h"]],color=_ccol,linewidth=0.9,
                             alpha=0.55,zorder=4,solid_capstyle="butt")
                _bt=max(c["o"],c["c"]); _bb=min(c["o"],c["c"])
                if _bt-_bb < step*0.06:          # doji: keep it visible
                    _mid=(_bt+_bb)/2.0; _bt=_mid+step*0.03; _bb=_mid-step*0.03
                self.ax.plot([_x,_x],[_bb,_bt],color=_ccol,linewidth=3.4,
                             alpha=0.95,zorder=4,solid_capstyle="butt")
                # absorption: make it unmissable - tinted column behind the
                # candle, bright band across it, and a label above.
                if i in absorb:
                    self.ax.add_patch(Rectangle((i-colw,lo-pad),2*colw,(hi+pad)-(lo-pad),
                        facecolor=ABSORBC, alpha=0.10, edgecolor="none", zorder=0.5))
                    self.ax.add_patch(Rectangle((i-colw,c["l"]),2*colw,max(c["h"]-c["l"],step),
                        fill=False, edgecolor=ABSORBC, linewidth=2.4, zorder=8.5))
                    self.ax.text(i, c["h"]+(hi-lo)*0.055, "ABSORB", color=ABSORBC,
                        fontsize=9, fontweight="bold", ha="center", va="bottom",
                        zorder=9, clip_on=True)
                _sh=_pb_shape(c)
                if _sh:
                    self.ax.text(i, c["h"]+(hi-lo)*0.022, _sh, color=(BEAR if _sh=="P" else BULL), fontsize=10, ha="center", va="bottom", zorder=8, alpha=0.75, clip_on=True)
                # delta footer (blended: x data, y axes-fraction)
                # numbers
                if show_text:
                    for lvl,(bv,av) in rows.items():
                        self.ax.text(i-0.04, lvl, fmtv(bv), color=(BEAR if lvl in rset else FG), fontsize=_fs, fontweight=("bold" if lvl in rset else "normal"), ha="right", va="center", zorder=7, clip_on=True)
                        self.ax.text(i+0.04, lvl, fmtv(av), color=(BULL if lvl in bset else FG), fontsize=_fs, fontweight=("bold" if lvl in bset else "normal"), ha="left", va="center", zorder=7, clip_on=True)
                        if atas: self.ax.text(i, lvl, "x", color="#5a6a8a", fontsize=_fs*0.75, ha="center", va="center", zorder=7, clip_on=True)
            if cell_patches:
                pc=PatchCollection(cell_patches, match_original=False); pc.set_facecolor(cell_colors); pc.set_edgecolor("none"); pc.set_zorder(1)
                self.ax.add_collection(pc)
            if prof_patches:
                pp=PatchCollection(prof_patches, match_original=False); pp.set_facecolor(prof_colors); pp.set_edgecolor("none"); pp.set_zorder(3.5)
                self.ax.add_collection(pp)
            if edge_patches:
                ec=PatchCollection(edge_patches, match_original=False); ec.set_facecolor("none"); ec.set_edgecolor("#ffe14d"); ec.set_linewidth(0.8); ec.set_alpha(0.9); ec.set_zorder(5)
                self.ax.add_collection(ec)
            # per-candle delta footer + delta divergence marker
            # Divergence = candle direction and delta sign disagree, i.e. price
            # closed up while aggressive sellers dominated (or the reverse).
            # It is a WARNING that the move lacked participation, not a signal:
            # divergences resolve into reversals often enough to notice and far
            # too rarely to trade on their own. Only flagged when the candle has
            # a real body and the delta is not trivially small.
            tb=mtransforms.blended_transform_factory(self.ax.transData, self.ax.transAxes)
            _dmax=max((abs(cands[i]["delta"]) for i in vis_idx), default=0.0)
            for i in vis_idx:
                c=cands[i]; d=c["delta"]
                pass   # delta now lives in the statistics table under the chart
                body=c["c"]-c["o"]; rng=c["h"]-c["l"]
                if rng>0 and abs(body)>=rng*0.25 and _dmax>0 and abs(d)>=_dmax*0.15:
                    if body>0 and d<0:      # up candle, sellers were the aggressors
                        self.ax.text(i, c["l"]-(hi-lo)*0.022, "\u25bc", color=BEAR, fontsize=9,
                            ha="center", va="top", zorder=8, clip_on=True)
                    elif body<0 and d>0:    # down candle, buyers were the aggressors
                        self.ax.text(i, c["l"]-(hi-lo)*0.022, "\u25b2", color=BULL, fontsize=9,
                            ha="center", va="top", zorder=8, clip_on=True)
            # opening range (14:30-15:00 UK)
            if getattr(self, "show_or", False):
                orr=self._or_levels()
                if orr:
                    ORC="#ff6fa8"; ORP="#7CFC00"
                    _rng=max(hi-lo, step*4)
                    if not keep:   # pull the range into view when it is reasonably close
                        _near=[v for v in (orr["hi"], orr["lo"], orr["poc"]) if lo-_rng*0.25 <= v <= hi+_rng*0.25]
                        if _near: ylim=(min(ylim[0], min(_near)-pad), max(ylim[1], max(_near)+pad))
                    for _v,_lab,_col,_ls,_lw in ((orr["hi"],"ORH",ORC,"-",1.5),(orr["lo"],"ORL",ORC,"-",1.5),
                                                 (orr["mid"],"OR mid",ORC,(0,(3,3)),0.9),(orr["poc"],"OR POC",ORP,"-",1.6)):
                        self.ax.axhline(_v, color=_col, linestyle=_ls, linewidth=_lw, alpha=0.85, zorder=5.5)
                        self.ax.text(xlim[0]+0.15, _v, f" {_lab} {_v:,.6g}" + (" (forming)" if orr["forming"] and _lab=="ORH" else ""),
                                     color=_col, fontsize=8, fontweight="bold", ha="left", va="bottom", zorder=9, clip_on=True,
                                     bbox=dict(boxstyle="round,pad=0.1", fc=AX, ec="none", alpha=0.7))
                    _above=[(l,v) for l,v in (("ORH",orr["hi"]),("OR POC",orr["poc"]),("ORL",orr["lo"])) if v>ylim[1]]
                    _below=[(l,v) for l,v in (("ORH",orr["hi"]),("OR POC",orr["poc"]),("ORL",orr["lo"])) if v<ylim[0]]
                    if _above:
                        _l,_v=min(_above,key=lambda t:t[1])
                        self.ax.text(0.5,0.985,f"\u25b2 {_l} {_v:,.6g} above" + (f"  (+{len(_above)-1} more)" if len(_above)>1 else ""),
                                     transform=self.ax.transAxes,color="#ff6fa8",fontsize=9,fontweight="bold",ha="center",va="top",zorder=10,
                                     bbox=dict(boxstyle="round,pad=0.2",fc=AX,ec="#ff6fa8",alpha=0.85))
                    if _below:
                        _l,_v=max(_below,key=lambda t:t[1])
                        self.ax.text(0.5,0.015,f"\u25bc {_l} {_v:,.6g} below" + (f"  (+{len(_below)-1} more)" if len(_below)>1 else ""),
                                     transform=self.ax.transAxes,color="#ff6fa8",fontsize=9,fontweight="bold",ha="center",va="bottom",zorder=10,
                                     bbox=dict(boxstyle="round,pad=0.2",fc=AX,ec="#ff6fa8",alpha=0.85))
            # current price line
            if lp:
                self.ax.axhline(lp, color=PRICEC, linewidth=0.8, alpha=0.7, zorder=4)
                # price tag on the right edge of the gold line
                _tlp=mtransforms.blended_transform_factory(self.ax.transAxes, self.ax.transData)
                self.ax.text(1.003, lp, f"{lp:,.6g}", transform=_tlp, color="#0a0e1a", fontsize=8.5, fontweight="bold",
                             ha="left", va="center", zorder=11, clip_on=False,
                             bbox=dict(boxstyle="round,pad=0.25", fc=PRICEC, ec="none", alpha=0.95))
            # --- order-flow SETUP levels + first-touch alerts (the 4-step pattern) ---
            if getattr(self, "show_setups", True) and lp:
                try:
                    active, touches = self.tracker.update(cands, step, lp, self.ratio)
                    # only the 5 levels nearest price, as short segments on the right
                    _live=[lv for lv in active if lv.get("armed") and not lv.get("triggered")]
                    _live=sorted(_live, key=lambda lv: abs(lv["price"]-lp))[:5]
                    _xs=max(xlim[0], n-7)
                    for lv in _live:
                        col = ("#39d98a" if lv["dir"] == "bull" else "#ff5d6c") if lv["kind"] == "stacked-imb" else ("#7aa2ff" if lv["kind"] == "poc-stack" else "#ffa64d")
                        self.ax.hlines(lv["price"], _xs, n - 0.5, color=col, linewidth=1.0, linestyle=(0, (4, 3)), alpha=0.5, zorder=5)
                        self.ax.text(n - 0.45, lv["price"], " " + SETUP_LBL.get(lv["kind"], lv["kind"]), color=col, fontsize=8, ha="left", va="center", zorder=6, clip_on=False)
                    for lv in touches:
                        self.ax.axhline(lv["price"], color=ALERTC, linewidth=2.6, zorder=9.5)
                        self.ax.text(n * 0.5, lv["price"], "FIRST TOUCH  " + SETUP_LBL.get(lv["kind"], lv["kind"]) + " " + lv.get("dir", ""), color=ALERTC, fontsize=10, fontweight="bold", ha="center", va="bottom", zorder=10, clip_on=True)
                        self.status.config(text="\u26a1 FIRST TOUCH " + lv["kind"] + " " + lv.get("dir", "") + f" @ {lv['price']:g}")
                        self._setup_beep()
                except Exception:
                    pass
            # cumulative delta panel (running total since the app started on this symbol)
            _cvd=[]; _run=0.0
            for c in cands: _run+=c["delta"]; _cvd.append(_run)
            _xs=list(range(n))
            self.ax_cvd.axhline(0, color=GRID, linewidth=0.8)
            self.ax_cvd.plot(_xs, _cvd, color="#e8eaf0", linewidth=1.3, zorder=3)
            self.ax_cvd.fill_between(_xs, _cvd, 0, where=[v>=0 for v in _cvd], color=UP, alpha=0.18, interpolate=True)
            self.ax_cvd.fill_between(_xs, _cvd, 0, where=[v<0 for v in _cvd], color=DN, alpha=0.18, interpolate=True)
            _cv=[_cvd[i] for i in vis_idx] or _cvd
            _cl,_ch=min(_cv+[0]),max(_cv+[0]); _cp=(_ch-_cl)*0.15 or 1
            self.ax_cvd.set_ylim(_cl-_cp,_ch+_cp)
            self.ax_cvd.text(0.004, 0.92, "cum delta", transform=self.ax_cvd.transAxes, color=FG, fontsize=8, va="top", alpha=0.8)
            self.ax_cvd.grid(True, axis="y", color=GRID, linewidth=0.4, alpha=0.3)
            # statistics table (ATAS style): Volume / Delta / Cum delta per candle
            self.ax_st.set_ylim(0,3); self.ax_st.set_yticks([])
            _vmax=max((cands[i]["bid"]+cands[i]["ask"] for i in vis_idx), default=1.0) or 1.0
            _dmx=max((abs(cands[i]["delta"]) for i in vis_idx), default=1.0) or 1.0
            _cmx=max((abs(_cvd[i]) for i in vis_idx), default=1.0) or 1.0
            for i in vis_idx:
                c=cands[i]; _v=c["bid"]+c["ask"]; _d=c["delta"]
                for _row,_val,_col,_alpha in ((2,_v,"#4f7fbf",0.10+0.6*min(_v/_vmax,1)),
                                              (1,_d,(UP if _d>=0 else DN),0.10+0.6*min(abs(_d)/_dmx,1)),
                                              (0,_cvd[i],(UP if _cvd[i]>=0 else DN),0.08+0.45*min(abs(_cvd[i])/_cmx,1))):
                    self.ax_st.add_patch(Rectangle((i-0.47,_row+0.06),0.94,0.88, facecolor=_col, alpha=_alpha, edgecolor="none"))
                    _txt=fmtv(abs(_val)) if _row==2 else (("+" if _val>=0 else "-")+fmtv(abs(_val)))
                    self.ax_st.text(i, _row+0.5, _txt, color="#ffffff", fontsize=7.5, ha="center", va="center", clip_on=True)
            for _row,_lab in ((2,"Volume"),(1,"Delta"),(0,"Cum delta")):
                self.ax_st.text(-0.005, (_row+0.5)/3, _lab+" ", transform=self.ax_st.transAxes, color=FG, fontsize=7.5, ha="right", va="center")
            self.ax.tick_params(labelbottom=False); self.ax_cvd.tick_params(labelbottom=False)
            # x tick labels = candle times
            step_lbl=max(1, n//12)
            ticks=list(range(0,n,step_lbl)); self.ax_st.set_xticks(ticks)
            self.ax_st.set_xticklabels([time.strftime('%H:%M',time.gmtime(cands[i]["t0"]/1000)) for i in ticks], fontsize=7)
            cd=self._countdown(cands[-1]["t0"])
            self.ax.grid(True,axis="y",color=GRID,linewidth=0.4,alpha=0.3)
            self.ax.set_title(f"{self.symbol}  {self.interval}  footprint   next candle {cd}    view={self.view}  imb\u2265{int(self.ratio*100)}%  stack=box  POC=white  ABSORB=violet  OR=pink  OR POC=green  div=\u25b2\u25bc", color=FG, fontsize=10, loc="left")
            self.fig.subplots_adjust(left=0.065,right=0.94,top=0.94,bottom=0.05)
            self.ax.set_xlim(xlim); self.ax.set_ylim(ylim)
            self._drawn=True; self.canvas.draw_idle()
            age=time.time()-lu if lu else 999
            islive=conn and age<6
            self.led.config(fg=(LED_LIVE if islive else (LED_WAIT if conn else LED_DEAD)))
            state="LIVE" if islive else ("seeding/poll" if conn else "reconnecting")
            fit="follow" if self.autofit else "held/zoom"
            self._draw_ms=(time.perf_counter()-_t_draw)*1000
            self.status.config(text=f"{state} ({fit})  {self.symbol} {self.interval}  last={lp}  next {cd}  candles={_all_n}  step={step:g}  view={self.view}  imb={int(self.ratio*100)}%  {age:.0f}s ago  draw {self._draw_ms:.0f}ms")
        except Exception as e:
            self.status.config(text=f"draw error: {e}")

    def _schedule(self):
        self.redraw()
        # next redraw: quick when drawing is quick, backs off if a redraw is slow, never faster than 0.4 s
        _ms=getattr(self,'_draw_ms',300)
        self.root.after(int(max(400, min(2000, _ms*2.5))), self._schedule)

def _hex(h):
    h=h.lstrip("#"); return tuple(int(h[i:i+2],16)/255.0 for i in (0,2,4))

def _pb_shape(c):
    """P = volume fat at top (thin tail below); b = volume fat at bottom (thin tail up)."""
    rows=c["rows"]; step=c["step"]; lo=c["l"]; hi=c["h"]; rng=hi-lo
    if rng < step*4 or not rows: return None
    third=rng/3.0; vt=vm=vb=0.0
    for lvl,(bv,av) in rows.items():
        v=bv+av
        if lvl >= hi-third: vt+=v
        elif lvl <= lo+third: vb+=v
        else: vm+=v
    tot=vt+vm+vb
    if tot<=0: return None
    if vt>=vm and vt>=vb and vt>=1.3*max(vb,1e-9) and vt/tot>=0.40: return "P"
    if vb>=vm and vb>=vt and vb>=1.3*max(vt,1e-9) and vb/tot>=0.40: return "b"
    return None

if __name__=="__main__":
    root=tk.Tk(); root.geometry("1320x800")
    App(root); root.mainloop()
