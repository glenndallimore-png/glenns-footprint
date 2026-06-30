"""fp_app.py - Glenn's Footprint (crypto only, Binance USDT-perp, live).
Live aggTrades -> footprint candles. Two views (toggle): Clusters (heatmap) / Numbers (bidxask).
Highlights: diagonal imbalance (>=Imb%) and stacked imbalance zones (3+ in a row).
Per-candle delta footer, candle structure, current price, countdown, live LED.
Run with the bot venv pythonw.
"""
import time, threading
import numpy as np
import tkinter as tk
from tkinter import ttk
import matplotlib; matplotlib.use("TkAgg")
import matplotlib.transforms as mtransforms
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.collections import PatchCollection
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import fp_core as core

BG="#0a0e1a"; AX="#0f1526"; GRID="#1d2740"; FG="#c7d0e0"
UP="#26a69a"; DN="#ef5350"; BULL="#39d98a"; BEAR="#ff5d6c"
STACKB="#39d98a"; STACKR="#ff5d6c"; POCC="#F5A623"; PRICEC="#F5A623"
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
        self.root=root; root.title("Glenn's Footprint - live (Binance perp, crypto)"); root.configure(bg=BG)
        self.symbol="BTCUSDT"; self.interval="5m"; self.minutes=60; self.rowmode="auto"
        self.ratio=3.0; self.view="clusters"; self.all_symbols=[]
        self.store=core.FootStore(interval_sec=IV_SECS[self.interval])
        self.autofit=True; self._drawn=False
        self._build_controls(); self._build_chart()
        threading.Thread(target=self._load_symbols, daemon=True).start()
        self.reseed()
        threading.Thread(target=self._poll_loop, daemon=True).start()
        self._schedule()

    def _build_controls(self):
        bar=tk.Frame(self.root,bg=BG); bar.pack(side=tk.TOP,fill=tk.X,padx=8,pady=6)
        def lab(t): tk.Label(bar,text=t,bg=BG,fg=FG).pack(side=tk.LEFT,padx=(10,3))
        lab("Symbol")
        self.cb_sym=ttk.Combobox(bar,width=12,values=["BTCUSDT","SOLUSDT","HYPEUSDT","ETHUSDT","XRPUSDT"]); self.cb_sym.set(self.symbol); self.cb_sym.pack(side=tk.LEFT)
        self.cb_sym.bind("<KeyRelease>", self._filter_symbols)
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
        self.btn_view=tk.Button(bar,text="View: clusters",command=self.toggle_view,bg=GRID,fg=FG,relief=tk.FLAT,padx=8); self.btn_view.pack(side=tk.LEFT,padx=(10,4))
        self.btn_fit=tk.Button(bar,text="Auto-fit: ON",command=self.toggle_fit,bg=GRID,fg=FG,relief=tk.FLAT,padx=8); self.btn_fit.pack(side=tk.LEFT,padx=4)
        sb=tk.Frame(self.root,bg=BG); sb.pack(side=tk.BOTTOM,fill=tk.X)
        self.led=tk.Label(sb,text="\u25cf",bg=BG,fg=LED_OFF,font=("Segoe UI",12)); self.led.pack(side=tk.LEFT,padx=(12,3))
        self.status=tk.Label(sb,text="starting...",bg=BG,fg=FG,anchor="w"); self.status.pack(side=tk.LEFT,fill=tk.X,expand=True,padx=(0,10),pady=3)

    def _build_chart(self):
        frame=tk.Frame(self.root,bg=BG); frame.pack(side=tk.TOP,fill=tk.BOTH,expand=True)
        self.fig=Figure(figsize=(13,7),facecolor=BG)
        self.ax=self.fig.add_subplot(111,facecolor=AX)
        self.canvas=FigureCanvasTkAgg(self.fig,master=frame)
        self.canvas.get_tk_widget().pack(side=tk.TOP,fill=tk.BOTH,expand=True)
        self.toolbar=NavigationToolbar2Tk(self.canvas,frame); self.toolbar.update()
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

    def _filter_symbols(self, event):
        if event.keysym in ("Return","Tab","Escape","Up","Down","Left","Right"): return
        if not self.all_symbols: return
        typed=self.cb_sym.get().upper()
        matches=[s for s in self.all_symbols if typed in s] if typed else self.all_symbols
        self.cb_sym.config(values=matches[:60])

    def _set_ratio(self):
        try: self.ratio=float(self.cb_imb.get())/100.0
        except: self.ratio=3.0

    def toggle_fit(self):
        self.autofit=not self.autofit
        self.btn_fit.config(text="Auto-fit: ON" if self.autofit else "Auto-fit: OFF")

    def toggle_view(self):
        self.view="numbers" if self.view=="clusters" else "clusters"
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
        sym=self.cb_sym.get().upper().strip()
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
        if self.rowmode=="fine": return round(base*0.5,10)
        if self.rowmode=="coarse": return round(base*2,10)
        return base

    def reseed(self):
        ivs=IV_SECS.get(self.interval,300)
        # probe a price to fix the step, so rows are stable
        self.status.config(text=f"seeding {self.symbol} {self.interval} {self.minutes}m..."); self.led.config(fg=LED_WAIT)
        def go():
            try:
                probe=core.FootStore(interval_sec=ivs)
                probe.seed(self.symbol, minutes=1)
                _,_,_,lp,_=probe.snapshot()
                step=self._step_for(lp if lp else 100.0)
                self.store=core.FootStore(interval_sec=ivs, step=step)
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
        try:
            cands,conn,lu,lp,step=self.store.snapshot()
            keep=(not self.autofit) and self._drawn
            if keep: cxl=self.ax.get_xlim(); cyl=self.ax.get_ylim()
            self.ax.clear(); self.ax.set_facecolor(AX)
            for s in self.ax.spines.values(): s.set_color(GRID)
            self.ax.tick_params(colors=FG,labelsize=8)
            if not cands or step<=0:
                self.status.config(text="waiting for data..."); self.led.config(fg=LED_WAIT); self.canvas.draw_idle(); return
            n=len(cands)
            lo=min(c["l"] for c in cands); hi=max(c["h"] for c in cands); pad=(hi-lo)*0.04 or step
            xlim=cxl if keep else (-1,n); ylim=cyl if keep else (lo-pad,hi+(hi-lo)*0.10+step)
            x0v,x1v=xlim
            vis_idx=[i for i in range(n) if (i>=x0v-1 and i<=x1v+1)]
            # heatmap normalisation over visible cells
            maxv=1e-9
            for i in vis_idx:
                for (bv,av) in cands[i]["rows"].values():
                    if bv>maxv: maxv=bv
                    if av>maxv: maxv=av
            numbers = (self.view=="numbers")
            show_text = numbers and (len(vis_idx)<=26)
            cell_patches=[]; cell_colors=[]
            edge_patches=[]
            half=0.46
            base_a = 0.12 if numbers else 0.18
            span_a = 0.55 if numbers else 0.82
            for i in vis_idx:
                c=cands[i]; rows=c["rows"]
                bull,bear=core.imbalances(rows,step,self.ratio)
                bset=set(bull); rset=set(bear)
                for lvl,(bv,av) in rows.items():
                    y0=lvl-step/2.0
                    # bid (left half)
                    ab=base_a+span_a*min(bv/maxv,1.0)
                    cell_patches.append(Rectangle((i-half,y0),half,step)); cell_colors.append((*_hex(DN),ab))
                    # ask (right half)
                    aa=base_a+span_a*min(av/maxv,1.0)
                    cell_patches.append(Rectangle((i,y0),half,step)); cell_colors.append((*_hex(UP),aa))
                    # imbalance edges
                    if lvl in bset:
                        edge_patches.append(Rectangle((i,y0),half,step))
                    if lvl in rset:
                        edge_patches.append(Rectangle((i-half,y0),half,step))
                # stacked imbalance zones (the key levels)
                for (a,b,cnt) in core.stacks(bull,step):
                    self.ax.add_patch(Rectangle((i-0.48,a-step/2),0.96,(b-a)+step, fill=False, edgecolor=STACKB, linewidth=1.6, zorder=6))
                for (a,b,cnt) in core.stacks(bear,step):
                    self.ax.add_patch(Rectangle((i-0.48,a-step/2),0.96,(b-a)+step, fill=False, edgecolor=STACKR, linewidth=1.6, zorder=6))
                # faint candle structure
                self.ax.plot([i,i],[c["l"],c["h"]],color=GRID,linewidth=0.6,alpha=0.7,zorder=2)
                _sh=_pb_shape(c)
                if _sh:
                    self.ax.text(i, c["h"]+(hi-lo)*0.022, _sh, color=(BEAR if _sh=="P" else BULL), fontsize=17, fontweight="bold", ha="center", va="bottom", zorder=8, alpha=0.95, clip_on=True)
                # delta footer (blended: x data, y axes-fraction)
                # numbers
                if show_text:
                    for lvl,(bv,av) in rows.items():
                        self.ax.text(i-0.04, lvl, fmtv(bv), color=(BEAR if lvl in rset else FG), fontsize=6, ha="right", va="center", zorder=7, clip_on=True)
                        self.ax.text(i+0.04, lvl, fmtv(av), color=(BULL if lvl in bset else FG), fontsize=6, ha="left", va="center", zorder=7, clip_on=True)
            if cell_patches:
                pc=PatchCollection(cell_patches, match_original=False); pc.set_facecolor(cell_colors); pc.set_edgecolor("none"); pc.set_zorder(1)
                self.ax.add_collection(pc)
            if edge_patches:
                ec=PatchCollection(edge_patches, match_original=False); ec.set_facecolor("none"); ec.set_edgecolor("#ffe14d"); ec.set_linewidth(0.8); ec.set_alpha(0.9); ec.set_zorder(5)
                self.ax.add_collection(ec)
            # per-candle delta footer
            tb=mtransforms.blended_transform_factory(self.ax.transData, self.ax.transAxes)
            for i in vis_idx:
                d=cands[i]["delta"]
                self.ax.text(i, 0.008, fmtv(abs(d)), color=(UP if d>=0 else DN), fontsize=6.5, ha="center", va="bottom", transform=tb, zorder=7)
            # current price line
            if lp:
                self.ax.axhline(lp, color=PRICEC, linewidth=0.8, alpha=0.7, zorder=4)
            # x tick labels = candle times
            step_lbl=max(1, n//12)
            ticks=list(range(0,n,step_lbl)); self.ax.set_xticks(ticks)
            self.ax.set_xticklabels([time.strftime('%H:%M',time.gmtime(cands[i]["t0"]/1000)) for i in ticks], fontsize=7)
            cd=self._countdown(cands[-1]["t0"])
            self.ax.grid(True,axis="y",color=GRID,linewidth=0.4,alpha=0.3)
            self.ax.set_title(f"{self.symbol}  {self.interval}  footprint   next candle {cd}    bid=red ask=green  imb\u2265{int(self.ratio*100)}%  stack=box  delta=footer", color=FG, fontsize=10, loc="left")
            self.fig.subplots_adjust(left=0.06,right=0.985,top=0.94,bottom=0.07)
            self.ax.set_xlim(xlim); self.ax.set_ylim(ylim)
            self._drawn=True; self.canvas.draw_idle()
            age=time.time()-lu if lu else 999
            islive=conn and age<6
            self.led.config(fg=(LED_LIVE if islive else (LED_WAIT if conn else LED_DEAD)))
            state="LIVE" if islive else ("seeding/poll" if conn else "reconnecting")
            fit="follow" if self.autofit else "held/zoom"
            self.status.config(text=f"{state} ({fit})  {self.symbol} {self.interval}  last={lp}  next {cd}  candles={n}  step={step:g}  view={self.view}  imb={int(self.ratio*100)}%  {age:.0f}s ago")
        except Exception as e:
            self.status.config(text=f"draw error: {e}")

    def _schedule(self):
        self.redraw(); self.root.after(1500,self._schedule)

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
