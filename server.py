import time, json, hmac, hashlib, requests, traceback
from flask import Flask, request, jsonify
from threading import Thread

app = Flask(__name__)

# --- КЛЮЧИ ---
KEYS = {
    "REAL": {
        "key": "bg_6afdd54a748c66ab276a64480d18cf5a", 
        "secret": "596772aef19492ddd6becffece296985ab0bcfe191c233bbb6ea5a43461a31ea", 
        "pass": "SpicesTeamBot2026"
    },
    "DEMO": {
        "key": "bg_b9e84467d6e2f897f91868bc11b80ab9", 
        "secret": "42ad8b81a79d0763d534a6f6aa1d389e909398eb27bb46e4e7fb404e844dc121", 
        "pass": "SpicesTeamBot2026"
    }
}

GEMINI_API_KEY = "AIzaSyBtMEc3OrT3nKaWq78dnEL09Sybf215qPo"

STATE = {
    "mode": "DEMO",
    "strategy": "SCALPER",
    "top_count": 50,
    "active": 0,
    "margin": 5.0,
    "last_coin": "N/A",
    "last_rsi": 0,
    "last_score": 0,
    "balance": "0.0",
    "last_check": "Никогда",
    "logs": ["Сервер Vortex + Gemini AI запущен"]
}

def add_log(msg):
    t = time.strftime("%H:%M:%S")
    STATE["logs"].append(f"[{t}] {msg}")
    if len(STATE["logs"]) > 10: STATE["logs"].pop(0)
    print(f"[LOG] {msg}")

def bitget_request(path, method, body=""):
    try:
        mode = STATE["mode"]
        ts = str(int(time.time() * 1000))
        method = method.upper()
        
        sign_str = ts + method + path + (body if method == "POST" else "")
        
        signature = hmac.new(
            KEYS[mode]["secret"].encode('utf-8'), 
            sign_str.encode('utf-8'), 
            hashlib.sha256
        ).hexdigest()
        
        headers = {
            "ACCESS-KEY": KEYS[mode]["key"],
            "ACCESS-SIGN": signature,
            "ACCESS-PASSPHRASE": KEYS[mode]["pass"],
            "ACCESS-TIMESTAMP": ts,
            "Content-Type": "application/json"
        }
        
        if mode == "DEMO":
            headers["X-SIMULATED-TRADING"] = "1"
            
        url = f"https://api.bitget.com{path}"
        return requests.request(method, url, headers=headers, data=body, timeout=10)
    except:
        return None

def ask_gemini(coin, rsi, prices):
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"
        prompt = f"Ты опытный скальпер. Монета: {coin}. Текущий RSI: {round(rsi, 2)}. Последние 5 цен закрытия (5m таймфрейм): {prices[-5:]}. Оцени ситуацию для быстрого входа в лонг. Ответь строго одним словом: BUY или WAIT."
        
        payload = {
            "contents": [{"parts": [{"text": prompt}]}]
        }
        
        res = requests.post(url, json=payload, timeout=10)
        if res.status_code == 200:
            answer = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip().upper()
            return "BUY" in answer
        return False
    except:
        return False

def analyze_market(coin):
    try:
        tf = "5m" if STATE["strategy"] == "SCALPER" else "15m"
        url = f"https://api.bitget.com/api/v2/mix/market/candles?symbol={coin}&productType=USDT-FUTURES&granularity={tf}&limit=50"
        r = requests.get(url, timeout=5).json()
        if r.get("code") != "00000": return False, 0, 0
        
        c = [float(i[4]) for i in r["data"]][::-1]
        if len(c) < 20: return False, 0, 0
        
        diffs = [c[i] - c[i-1] for i in range(1, len(c))]
        avg_gain = sum([d for d in diffs[-14:] if d > 0]) / 14
        avg_loss = sum([-d for d in diffs[-14:] if d < 0]) / 14
        rsi = 100 - (100 / (1 + (avg_gain / avg_loss))) if avg_loss != 0 else 100
        
        score = 0
        if rsi < (35 if STATE["strategy"] == "SCALPER" else 30): score += 1
        if c[-1] < (sum(c[-20:]) / 20): score += 1
        
        tech_signal = score >= (1 if STATE["strategy"] == "SCALPER" else 2)
        
        # Если технический анализ дает добро, спрашиваем ИИ
        if tech_signal:
            ai_approved = ask_gemini(coin, rsi, c)
            if ai_approved:
                score += 5 # Бонусный вес от ИИ
                return True, rsi, score
                
        return False, rsi, score
    except:
        return False, 0, 0

def execute_trade(coin, price):
    try:
        size = "{:.3f}".format(STATE["margin"] / price)
        body = json.dumps({"symbol": coin, "productType": "USDT-FUTURES", "marginCoin": "USDT", "side": "buy", "orderType": "market", "size": size, "tradeSide": "open"})
        res = bitget_request("/api/v2/mix/order/place-order", "POST", body)
        if res and res.json().get("code") == "00000":
            add_log(f"✅ ВХОД ИИ: {coin}")
            t_body = json.dumps({"symbol": coin, "productType": "USDT-FUTURES", "marginCoin": "USDT", "side": "sell", "orderType": "trailing_stop", "size": size, "triggerPrice": "{:.4f}".format(price * 1.01), "callbackRate": "0.5", "tradeSide": "close"})
            bitget_request("/api/v2/mix/order/place-trailing-stop-order", "POST", t_body)
    except: pass

def scanner_loop():
    print("[SYSTEM] Основной цикл и связь с Gemini установлены")
    while True:
        try:
            # Обновление баланса
            res = bitget_request("/api/v2/mix/account/accounts?symbol=USDT&marginCoin=USDT", "GET")
            if res and res.status_code == 200:
                data = res.json()
                if data.get("code") == "00000":
                    STATE["balance"] = data["data"][0].get("available", "0.0")
                    STATE["last_check"] = time.strftime("%H:%M:%S")

            if STATE["active"] == 1:
                r = requests.get("https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES", timeout=5).json()
                tickers = sorted(r["data"], key=lambda x: float(x.get('quoteVolume', 0)), reverse=True)
                active_coins = [i["symbol"] for i in tickers if "USDT" in i["symbol"]][:STATE["top_count"]]
                
                for coin in active_coins:
                    if STATE["active"] == 0: break
                    sig, rsi, sc = analyze_market(coin)
                    STATE["last_coin"], STATE["last_rsi"], STATE["last_score"] = coin, round(rsi, 1), sc
                    if sig:
                        p = float(next(i['lastPr'] for i in tickers if i['symbol'] == coin))
                        execute_trade(coin, p)
                        time.sleep(30)
                    time.sleep(0.5)
            else:
                time.sleep(5)
        except:
            time.sleep(5)

@app.route('/balance/demo')
def get_balance():
    return jsonify({"code": "00000", "data": [{"available": STATE["balance"]}], "msg": STATE["last_check"]}), 200

@app.route('/update', methods=['GET', 'POST'])
def update():
    global STATE
    if request.method == 'GET':
        t, p, v = request.args.get('type'), request.args.get('param'), request.args.get('val')
        try:
            if t == "system":
                if p == "strategy": STATE["strategy"] = "SCALPER" if v == "1" else "SNIPER"
                if p == "mode": STATE["mode"] = "REAL" if v == "1" else "DEMO"
                if p == "top_count": STATE["top_count"] = int(float(v))
            if t == "futures":
                if p == "active": STATE["active"] = int(float(v))
                if p == "margin": STATE["margin"] = float(v)
            return jsonify({"status": "ok"}), 200
        except:
            return jsonify({"status": "error"}), 200
            
    return jsonify({
        "active": int(STATE["active"]),
        "strategy": STATE["strategy"],
        "mode": STATE["mode"],
        "top_count": int(STATE["top_count"]),
        "stats": {
            "last_coin": STATE["last_coin"],
            "last_rsi": STATE["last_rsi"],
            "last_score": STATE["last_score"]
        },
        "logs": STATE["logs"]
    }), 200

if __name__ == '__main__':
    Thread(target=scanner_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=5000, threaded=True)
