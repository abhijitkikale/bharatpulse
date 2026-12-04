"""Champion setups (Afzal Lokhandwala's pattern list) for the Momentum tab.

The detectors and the scoring below are copied unchanged from the owner's own tool, `Champion screener/champion_screener_v3.py`
(add_indicators ... score_stock), so the dashboard means exactly what the tool means. Only the data source differs: the build keeps
its own 5-year OHLCV cache (data/stock_ohlcv.pkl) instead of downloading each stock again.
tests/test_champion.py runs this module and the owner's file side by side on the same prices and compares every result.

Everything after the copied block (screen / build_page) is new: the tool's quality gates, the data window and the compact page rows.
One deliberate difference: the data window is 1826 calendar days (5 years, as the tool's comment intends) instead of its 1300 (about 3.6 years)."""
import numpy as np
import pandas as pd

CONFIG = {
    'lookback_days':           1826,    # 5 years of calendar days. The owner's tool has 1300 here (its comment says ~5 years) but that is only ~3.6 years, which hides most multi-year patterns
    'short_lookback_days':     400,
    'prior_upmove_min_pct':    30,
    'prior_upmove_lookback':   180,
    'near_resistance_max_pct': 8.0,
    'min_base_days':           12,
    'max_base_days':           150,
    'cup_min_depth_pct':       12,
    'cup_max_depth_pct':       45,
    'cup_recovery_pct':        82,
    'myb_min_below_days':      504,
    'myb_high_lookback_days':  1260,
    'myb_breakout_ratio':      0.50,
    'myb_fresh_breakout_days': 130,
    'myr_min_days_since_bo':   20,
    'myr_max_days_since_bo':   65,
    'myr_retest_zone_pct':     5.0,
    'min_price':               2.0,
    'min_avg_volume':          50_000,
}

# ---------------------------------------------------------------- copied unchanged from champion_screener_v3.py ----------------------------------------------------------------
def add_indicators(df):
    c, h, l, v = df['Close'], df['High'], df['Low'], df['Volume']
    for span in [20, 50, 100, 200]:
        df[f'ema{span}'] = c.ewm(span=span, adjust=False).mean()
    tr = pd.concat([h-l, (h-c.shift()).abs(), (l-c.shift()).abs()], axis=1).max(axis=1)
    df['atr14']    = tr.rolling(14).mean()
    df['atr_pct']  = df['atr14'] / c * 100
    df['vol_ma20'] = v.rolling(20).mean()
    df['vol_ma5']  = v.rolling(5).mean()
    df['range_5d'] = (h.rolling(5).max() - l.rolling(5).min()) / c * 100
    df['range_20d']= (h.rolling(20).max()- l.rolling(20).min())/ c * 100
    df['high_52w'] = h.rolling(min(252, len(df))).max()
    return df


# ================================================================
#  STANDARD CHECKS (unchanged from v2)
# ================================================================

def chk_stage2(df):
    r    = df.iloc[-1]
    c    = float(r['Close'])
    e20  = float(r['ema20'])
    e50  = float(r['ema50'])
    e200 = float(r['ema200'])
    ordered = c > e20 > e50 > e200
    prev = df.iloc[-10] if len(df) > 10 else df.iloc[-1]
    rising = (e20 > float(prev['ema20']) and
              e50 > float(prev['ema50']) and
              e200> float(prev['ema200']))
    return (ordered and rising), {
        'ema20': round(e20,2), 'ema50': round(e50,2),
        'ema100': round(float(r['ema100']),2), 'ema200': round(e200,2)
    }

def chk_prior_upmove(df, min_pct=30, lb=180):
    lb  = min(lb, len(df))
    lo  = float(df['Low'].iloc[-lb:].min())
    cur = float(df['Close'].iloc[-1])
    pct = (cur - lo) / lo * 100 if lo > 0 else 0
    return (pct >= min_pct), round(pct, 1)

def chk_near_resistance(df, max_pct=8.0):
    cur  = float(df['Close'].iloc[-1])
    h52  = float(df['High'].rolling(min(252,len(df))).max().iloc[-1])
    h6m  = float(df['High'].rolling(min(126,len(df))).max().iloc[-1])
    res  = min(h52, h6m * 1.02)
    dist = (res - cur) / res * 100
    return (dist <= max_pct), round(res, 2), round(dist, 1)

def chk_volatility(df):
    r = df.iloc[-1]
    atr_now = float(r['atr_pct'])
    atr_old = float(df['atr_pct'].iloc[-60]) if len(df) > 60 else atr_now
    if atr_now < atr_old * 0.82: return True, 'declining'
    rng5  = float(r['range_5d'])
    rng20 = float(r['range_20d'])
    if rng20 > 0 and rng5 < rng20 * 0.65: return True, 'tightening'
    return False, 'normal'

def chk_volume(df):
    r    = df.iloc[-1]
    vm20 = float(r['vol_ma20']) if float(r['vol_ma20']) > 0 else 1
    vm5  = float(r['vol_ma5'])
    ratio= round(vm5 / vm20, 2)
    if ratio < 0.80: return True, 'contracting', ratio
    if ratio > 1.20: return True, 'expanding',   ratio
    return False, 'normal', ratio

def chk_base_duration(df, min_d=12, max_d=150):
    h52   = float(df['High'].rolling(min(252,len(df))).max().iloc[-1])
    zone  = h52 * 0.85
    days  = 0
    for i in range(len(df)-1, max(0, len(df)-max_d-20), -1):
        if float(df['Close'].iloc[i]) >= zone:
            days += 1
        else:
            break
    return (min_d <= days <= max_d), min(days, max_d)


# ================================================================
#  STANDARD PATTERN DETECTION (unchanged from v2)
# ================================================================

def _swing_lows(series, w=4):
    lows, arr = [], series.values
    for i in range(w, len(arr)-w):
        if all(arr[i] <= arr[i-j] for j in range(1,w+1)) and \
           all(arr[i] <= arr[i+j] for j in range(1,w+1)):
            lows.append((i, float(arr[i])))
    return lows

def _swing_highs(series, w=4):
    highs, arr = [], series.values
    for i in range(w, len(arr)-w):
        if all(arr[i] >= arr[i-j] for j in range(1,w+1)) and \
           all(arr[i] >= arr[i+j] for j in range(1,w+1)):
            highs.append((i, float(arr[i])))
    return highs

def detect_cup_handle(df):
    window = min(250, len(df))
    data   = df.iloc[-window:]
    close  = data['Close']
    n      = len(close)
    lh_sec = close.iloc[:int(n*0.35)]
    if lh_sec.empty: return False, {}
    lh_pos = int(lh_sec.values.argmax())
    lh_p   = float(lh_sec.iloc[lh_pos])
    cb_s   = lh_pos + 5
    cb_e   = int(n * 0.75)
    if cb_s >= cb_e: return False, {}
    cb_sec = close.iloc[cb_s:cb_e]
    if len(cb_sec) < 5: return False, {}
    cb_pos = int(cb_sec.values.argmin()) + cb_s
    cb_p   = float(close.iloc[cb_pos])
    depth  = (lh_p - cb_p) / lh_p * 100
    if not (CONFIG['cup_min_depth_pct'] <= depth <= CONFIG['cup_max_depth_pct']):
        return False, {}
    rh_p = float(close.iloc[cb_pos:].max())
    rec  = (rh_p - cb_p) / (lh_p - cb_p) * 100 if (lh_p - cb_p) > 0 else 0
    if rec < CONFIG['cup_recovery_pct']: return False, {}
    cur  = float(close.iloc[-1])
    hpb  = (rh_p - cur) / rh_p * 100
    mid  = cb_p + (lh_p - cb_p) / 2
    handle = (3 <= hpb <= 15) and (cur > mid)
    pat  = 'cup_handle' if handle else 'cup'
    return True, {'pattern': pat, 'cup_depth_pct': round(depth,1),
                  'recovery_pct': round(rec,1),
                  'handle_pullback_pct': round(hpb,1) if handle else None}

def detect_ihs(df, window=120):
    data = df.iloc[-window:] if len(df) >= window else df
    lows = _swing_lows(data['Close'], w=4)
    if len(lows) < 3: return False, {}
    ls_i, ls_p = lows[-3]
    h_i,  h_p  = lows[-2]
    rs_i, rs_p = lows[-1]
    if not (h_p < ls_p and h_p < rs_p): return False, {}
    sdiff = abs(ls_p - rs_p) / max(ls_p,rs_p) * 100
    if sdiff > 15: return False, {}
    cur = float(data['Close'].iloc[-1])
    if cur <= rs_p * 1.02: return False, {}
    return True, {'pattern':'inverse_hns','left_shoulder':round(ls_p,2),
                  'head':round(h_p,2),'right_shoulder':round(rs_p,2),
                  'shoulder_similarity':round(sdiff,1)}

def detect_stair_step(df, window=120):
    data  = df.iloc[-window:] if len(df) >= window else df
    highs = _swing_highs(data['Close'], w=5)
    lows  = _swing_lows (data['Close'], w=5)
    if len(highs) < 3 or len(lows) < 3: return False
    rh = [p for _,p in highs[-4:]]
    rl = [p for _,p in lows [-4:]]
    return (all(rh[i]<rh[i+1] for i in range(len(rh)-1)) and
            all(rl[i]<rl[i+1] for i in range(len(rl)-1)))

def detect_tight_range(df):
    r = df.iloc[-1]
    rng5  = float(r['range_5d'])
    rng20 = float(r['range_20d'])
    return rng20 > 0 and rng5 < rng20 * 0.50


# ================================================================
#  MULTI-YEAR BREAKOUT DETECTION  (NEW in v3)
# ================================================================
#
#  Visual reference (from user's diagram):
#
#   Old ATH ────────────────────────────── (upper dotted line)
#              │
#              │  cup depth
#              │
#   BO level ──┼──────────────────────────  ← bottom + (depth × 0.50)
#              │                            (lower dotted line)
#              │
#   Cup bottom ┘  (after 2+ years declining)
#
#  MYB = price JUST crossed the BO level  (< 6 months ago)
#  MYR = price crossed BO level 1–3 months ago,
#        went higher, now pulled back to retest BO level
# ================================================================

def detect_multiyear_breakout(df):
    """
    Detect multi-year cup breakout at the 50% depth level.

    Returns (pattern_type, details_dict)
    pattern_type: 'myb' | 'myr' | None
    """
    n   = len(df)
    cfg = CONFIG
    close = df['Close']
    high  = df['High']
    low   = df['Low']

    # ── 1. Find the multi-year high (cup LEFT RIM) ────────────────
    # Look in the full 5-year window but must be at least
    # myb_min_below_days from the end (so it's truly "old")
    min_rim_age = cfg['myb_min_below_days']       # ~2 years in trading days
    max_lookback= min(cfg['myb_high_lookback_days'], n)

    if n < min_rim_age + 100:
        return None, {}

    # Search window: from (max_lookback bars ago) to (min_rim_age bars ago)
    search_start = n - max_lookback
    search_end   = n - min_rim_age

    if search_start >= search_end:
        return None, {}

    rim_window   = high.iloc[search_start:search_end]
    rim_pos_rel  = int(rim_window.values.argmax())   # position within window
    rim_pos_abs  = search_start + rim_pos_rel         # absolute position in df
    rim_price    = float(rim_window.iloc[rim_pos_rel])

    # ── 2. Find the cup BOTTOM ────────────────────────────────────
    # Must be AFTER the rim and BEFORE recent months
    bottom_start = rim_pos_abs + 20
    bottom_end   = n - cfg['myb_fresh_breakout_days']

    if bottom_start >= bottom_end:
        return None, {}

    bottom_window = low.iloc[bottom_start:bottom_end]
    if bottom_window.empty:
        return None, {}

    bottom_pos_rel = int(bottom_window.values.argmin())
    bottom_pos_abs = bottom_start + bottom_pos_rel
    bottom_price   = float(bottom_window.iloc[bottom_pos_rel])

    # ── 3. Cup depth and 50% breakout level ───────────────────────
    cup_depth = rim_price - bottom_price
    if cup_depth <= 0:
        return None, {}

    depth_pct    = cup_depth / rim_price * 100
    bo_level     = bottom_price + cup_depth * cfg['myb_breakout_ratio']
    # bo_level is our TRIGGER LINE — the 50% recovery point

    # Sanity: cup must be meaningful (at least 15% deep from rim)
    if depth_pct < 15:
        return None, {}

    # ── 4. Check that price was BELOW the bo_level for long enough ─
    # Scan the period after the rim to confirm it was suppressed
    suppressed_days = 0
    for i in range(rim_pos_abs, n):
        if float(close.iloc[i]) < bo_level:
            suppressed_days += 1

    if suppressed_days < min_rim_age:
        return None, {}   # Didn't spend enough time below

    # ── 5. Find the BREAKOUT point ────────────────────────────────
    # Scan from recent_start backwards to find first day price
    # crossed above bo_level coming from below
    recent_start = n - cfg['myb_fresh_breakout_days']
    if recent_start < 0:
        recent_start = 0

    bo_day = None
    for i in range(recent_start, n):
        prev_close = float(close.iloc[i-1]) if i > 0 else float(close.iloc[i])
        curr_close = float(close.iloc[i])
        if prev_close < bo_level and curr_close >= bo_level:
            bo_day = i
            break

    if bo_day is None:
        # Check if currently above bo_level with a recent crossing
        # (could have crossed before our recent_start window)
        cur = float(close.iloc[-1])
        if cur >= bo_level:
            # Price is above but crossing was before our window — still valid MYB
            bo_day = recent_start
        else:
            return None, {}

    days_since_bo = n - 1 - bo_day
    cur_price     = float(close.iloc[-1])

    # ── 6. Classify: MYB or MYR ───────────────────────────────────
    details = {
        'rim_price':       round(rim_price, 2),
        'bottom_price':    round(bottom_price, 2),
        'cup_depth_pct':   round(depth_pct, 1),
        'bo_level':        round(bo_level, 2),
        'days_since_bo':   days_since_bo,
        'suppressed_days': suppressed_days,
        'years_suppressed':round(suppressed_days / 252, 1),
    }

    # MYR: breakout was 1–3 months ago, now retesting the level
    myr_min = cfg['myr_min_days_since_bo']
    myr_max = cfg['myr_max_days_since_bo']
    retest_zone = cfg['myr_retest_zone_pct'] / 100

    if myr_min <= days_since_bo <= myr_max:
        # Check if price went higher after breakout (confirmation)
        post_bo_high = float(close.iloc[bo_day:].max())
        went_higher  = post_bo_high > bo_level * 1.03   # at least 3% above

        # Check if currently retesting the BO level
        dist_to_bo = abs(cur_price - bo_level) / bo_level
        retesting  = dist_to_bo <= retest_zone

        if went_higher and retesting:
            details['pattern']       = 'myr'
            details['post_bo_high']  = round(post_bo_high, 2)
            details['dist_to_bo_pct']= round(dist_to_bo * 100, 1)
            return 'myr', details

    # MYB: fresh breakout within 6 months
    if days_since_bo <= cfg['myb_fresh_breakout_days']:
        if cur_price >= bo_level:   # Still above the level
            details['pattern'] = 'myb'
            return 'myb', details

    return None, {}


# ================================================================
#  SCORING ENGINE
# ================================================================

def score_stock(ticker, df, market='US'):
    res = {'ticker': ticker, 'market': market,
           'score': 0, 'tier': 0, 'patterns': [], 'flags': []}

    stage2, ema_data = chk_stage2(df)
    prior_ok, upmove = chk_prior_upmove(
        df, CONFIG['prior_upmove_min_pct'], CONFIG['prior_upmove_lookback'])

    res['stage2']           = stage2
    res['prior_upmove_pct'] = upmove
    res.update(ema_data)

    if not stage2:
        res['flags'].append('Not Stage 2')
        return res
    if not prior_ok:
        res['flags'].append(f'Weak prior move ({upmove:.0f}%)')
        return res

    score = 0
    cur   = float(df['Close'].iloc[-1])

    # ── 1. Multi-Year Breakout / Retest  (+3 MYR, +2 MYB) ────────
    my_pat, my_det = detect_multiyear_breakout(df)
    if my_pat == 'myr':
        score += 3
        res['patterns'].append('myr')
        res['my_details'] = my_det
        yrs = my_det.get('years_suppressed', '?')
        res['flags'].append(f'MYR {yrs}yr retest')
        res['bo_level']     = my_det.get('bo_level')
        res['cup_depth_pct_my'] = my_det.get('cup_depth_pct')
    elif my_pat == 'myb':
        score += 2
        res['patterns'].append('myb')
        res['my_details'] = my_det
        yrs = my_det.get('years_suppressed', '?')
        res['flags'].append(f'MYB {yrs}yr breakout')
        res['bo_level']     = my_det.get('bo_level')
        res['cup_depth_pct_my'] = my_det.get('cup_depth_pct')

    # ── 2. Near resistance (52W or 6M high) ──────────────────────
    near_res, resistance, dist = chk_near_resistance(
        df, CONFIG['near_resistance_max_pct'])
    res['resistance']                 = resistance
    res['distance_to_resistance_pct'] = dist

    if cur >= resistance * 0.99:
        score += 2; res['patterns'].append('breaking_out')
        res['flags'].append('Breaking out!')
    elif dist <= 3:
        score += 2; res['flags'].append('AT resistance')
    elif dist <= 6:
        score += 1; res['flags'].append('Near resistance')

    # ── 3. Volatility contraction ────────────────────────────────
    vol_ok, atr_d = chk_volatility(df)
    res['atr_trend'] = atr_d
    if vol_ok:
        score += 1; res['flags'].append(f'ATR {atr_d}')

    # ── 4. Volume ────────────────────────────────────────────────
    vs, vd, vr = chk_volume(df)
    res['volume_trend'] = vd; res['volume_ratio'] = vr
    if vs:
        score += 1
        res['flags'].append('Vol ' + ('expanding' if vd=='expanding' else 'contracting'))

    # ── 5. Base duration ─────────────────────────────────────────
    base_ok, base_days = chk_base_duration(
        df, CONFIG['min_base_days'], CONFIG['max_base_days'])
    res['base_days'] = base_days
    if base_ok:
        score += 1; res['flags'].append(f'Base {base_days}d')

    # ── 6. Tight range / coiling ─────────────────────────────────
    if detect_tight_range(df):
        score += 1; res['flags'].append('Coiling tight')

    # ── 7. Standard Cup & Handle (short-term) ────────────────────
    cup_ok, cup_d = detect_cup_handle(df)
    if cup_ok:
        score += 2
        res['patterns'].append(cup_d.get('pattern','cup'))
        res['cup_details'] = cup_d
        res['flags'].append(cup_d.get('pattern','cup').replace('_',' ').title())

    # ── 8. Inverse H&S ───────────────────────────────────────────
    ihs_ok, ihs_d = detect_ihs(df)
    if ihs_ok:
        score += 1; res['patterns'].append('inverse_hns')
        res['ihs_details'] = ihs_d; res['flags'].append('Inv H&S')

    # ── 9. Stair-step ────────────────────────────────────────────
    if detect_stair_step(df):
        score += 1; res['patterns'].append('stair_step')
        res['flags'].append('Stair-step')

    res['score'] = min(score, 10)
    if   res['score'] >= 8: res['tier'] = 1
    elif res['score'] >= 6: res['tier'] = 2
    elif res['score'] >= 4: res['tier'] = 3
    return res

# ---------------------------------------------------------------- new: gates, window and page rows ----------------------------------------------------------------
PATTERN_LABEL = {"myr": "Multi-year retest", "myb": "Multi-year breakout", "breaking_out": "Breaking out", "cup_handle": "Cup & handle", "cup": "Cup",
                 "inverse_hns": "Inverse H&S", "stair_step": "Stair-step"}


def screen(df):
    """df: one stock's daily Open/High/Low/Close/Volume. Same steps as the tool's main loop. Returns the tool's result dict, or None when the stock is skipped or not a setup (tier 0)."""
    df = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if len(df) < 50:
        return None
    df = df[df.index > df.index[-1] - pd.Timedelta(days=CONFIG["lookback_days"])]          # window in calendar days, like the tool's download
    if len(df) < 50:
        return None
    cur, avg_v = float(df["Close"].iloc[-1]), float(df["Volume"].mean())
    if cur < CONFIG["min_price"] or avg_v < CONFIG["min_avg_volume"]:
        return None
    df = add_indicators(df)
    r = score_stock("X", df)
    if r["tier"] <= 0:
        return None
    r["price"] = round(cur, 2)
    r["avg_volume"] = int(avg_v)
    r["52w_high"] = round(float(df["high_52w"].iloc[-1]), 2)
    return r


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return None if v != v else float(v)
    if isinstance(v, float) and v != v:
        return None
    return v


def page_row(r):
    """The few fields the page shows for one setup."""
    my = r.get("my_details") or {}
    return _clean({"sc": r["score"], "t": r["tier"], "p": r["patterns"], "f": r["flags"], "px": r["price"], "res": r.get("resistance"), "dist": r.get("distance_to_resistance_pct"),
                   "up": r.get("prior_upmove_pct"), "bo": r.get("bo_level"), "yrs": my.get("years_suppressed"), "cd": my.get("cup_depth_pct"), "dbo": my.get("days_since_bo"),
                   "base": r.get("base_days"), "vol": r.get("volume_trend"), "atr": r.get("atr_trend")})


def build_page(ohlcv, syms):
    """ohlcv: DataFrame with (field, SYMBOL.NS) columns. Returns {"asof", "rows": {symbol: page_row}} or None. Never raises."""
    try:
        if ohlcv is None or ohlcv.empty:
            return None
        have = set(ohlcv.columns.get_level_values(1))
        rows = {}
        for s in syms:
            col = s + ".NS"
            if col not in have:
                continue
            df = pd.DataFrame({f: ohlcv[(f, col)] for f in ("Open", "High", "Low", "Close", "Volume")})
            try:
                r = screen(df)
            except Exception as e:                  # one odd stock must not drop the others
                print("champion skipped", s, e)
                continue
            if r:
                rows[s] = page_row(r)
        return {"asof": ohlcv.dropna(how="all").index.max().strftime("%d %b %Y"), "rows": rows, "labels": PATTERN_LABEL}
    except Exception as e:
        print("champion skipped:", e)
        return None
