"""Вёрстка страницы оплаты: один HTML без внешних файлов, в стиле мини-приложения (DESIGN.md)."""

import html
import json

from slidelab.core.enums import Lang
from slidelab.core.i18n import money

TEXTS: dict[Lang, dict[str, str]] = {
    Lang.RU: {
        "doc": "Оплата — SlideLab",
        "order": "Заказ #{id}",
        "plan": "Пакет «{name}»",
        "plan_x": "Действует {days} дней",
        "sum": "сум",
        "s1": "Переведите точную сумму",
        "s1x": "Подойдёт любое приложение: Payme, Click, Uzum, ваш банк.",
        "s2": "Прикрепите скриншот чека",
        "s2x": "Проверим поступление и напишем вам в боте.",
        "copy": "Копировать",
        "copied": "Скопировано",
        "copy_sum": "Скопировать сумму",
        "holder": "Получатель",
        "pick": "Выбрать скриншот",
        "other": "Выбрать другой",
        "send": "Отправить чек",
        "sending": "Отправляем…",
        "ok": "Чек получили",
        "ok_x": "Проверим перевод и напишем вам в боте. Страницу можно закрыть.",
        "back": "Вернуться в бот",
        "bad": "Не получилось открыть картинку. Выберите другой скриншот.",
        "net": "Не отправилось. Проверьте интернет и попробуйте ещё раз.",
        "paid": "Уже оплачено",
        "paid_x": "Этот заказ оплачен. Всё остальное — в боте.",
        "closed": "Сейчас оплатить нельзя",
        "closed_x": "Заказ не ждёт оплату. Откройте его в боте.",
        "expired": "Ссылка не работает",
        "expired_x": "Она устарела или скопирована не полностью. Откройте оплату в боте ещё раз.",
    },
    Lang.UZ: {
        "doc": "To‘lov — SlideLab",
        "order": "#{id} buyurtma",
        "plan": "«{name}» paketi",
        "plan_x": "{days} kun amal qiladi",
        "sum": "so‘m",
        "s1": "Aniq summani o‘tkazing",
        "s1x": "Istalgan ilova bo‘ladi: Payme, Click, Uzum yoki bankingiz.",
        "s2": "Chek skrinshotini biriktiring",
        "s2x": "To‘lovni tekshirib, botda yozamiz.",
        "copy": "Nusxalash",
        "copied": "Nusxalandi",
        "copy_sum": "Summani nusxalash",
        "holder": "Qabul qiluvchi",
        "pick": "Skrinshot tanlash",
        "other": "Boshqasini tanlash",
        "send": "Chekni yuborish",
        "sending": "Yuborilmoqda…",
        "ok": "Chek qabul qilindi",
        "ok_x": "O‘tkazmani tekshirib, botda yozamiz. Sahifani yopish mumkin.",
        "back": "Botga qaytish",
        "bad": "Rasmni ochib bo‘lmadi. Boshqa skrinshot tanlang.",
        "net": "Yuborilmadi. Internetni tekshirib, qayta urinib ko‘ring.",
        "paid": "Allaqachon to‘langan",
        "paid_x": "Bu buyurtma to‘langan. Qolgani — botda.",
        "closed": "Hozir to‘lab bo‘lmaydi",
        "closed_x": "Buyurtma to‘lov kutmayapti. Uni botda oching.",
        "expired": "Havola ishlamayapti",
        "expired_x": "U eskirgan yoki to‘liq nusxalanmagan. To‘lovni botda qayta oching.",
    },
    Lang.EN: {
        "doc": "Payment — SlideLab",
        "order": "Order #{id}",
        "plan": "Pack «{name}»",
        "plan_x": "Valid for {days} days",
        "sum": "UZS",
        "s1": "Transfer the exact amount",
        "s1x": "Any app works: Payme, Click, Uzum or your bank.",
        "s2": "Attach the receipt screenshot",
        "s2x": "We'll check the transfer and message you in the bot.",
        "copy": "Copy",
        "copied": "Copied",
        "copy_sum": "Copy the amount",
        "holder": "Recipient",
        "pick": "Choose a screenshot",
        "other": "Choose another",
        "send": "Send the receipt",
        "sending": "Sending…",
        "ok": "Receipt received",
        "ok_x": "We'll check the transfer and message you in the bot. You can close this page.",
        "back": "Back to the bot",
        "bad": "Couldn't open the image. Choose another screenshot.",
        "net": "It wasn't sent. Check your connection and try again.",
        "paid": "Already paid",
        "paid_x": "This order is paid. Everything else is in the bot.",
        "closed": "Can't be paid right now",
        "closed_x": "This order isn't waiting for payment. Open it in the bot.",
        "expired": "This link doesn't work",
        "expired_x": "It has expired or was copied only in part. Open the payment in the bot again.",
    },
}

CSS = """
:root{--bg:#f5f5f7;--surface:#fff;--label:#1d1d1f;--secondary:#6a6a70;--line:rgba(0,0,0,.1);--fill:#ededf0;
--btn:linear-gradient(180deg,#48484a,#1d1d1f 48%,#000);--on:#fff;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--bg:#000;--surface:#161617;--label:#f5f5f7;--secondary:#a1a1a6;
--line:rgba(255,255,255,.12);--fill:#2a2a2c;--btn:linear-gradient(180deg,#fff,#d8d8dc);--on:#000}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--label);-webkit-text-size-adjust:100%;
font:16px/1.4 -apple-system,BlinkMacSystemFont,"SF Pro Text",Inter,Roboto,"Segoe UI",sans-serif}
main{max-width:460px;margin:0 auto;padding:24px 16px 40px}
header{font-weight:700;margin-bottom:24px}
h1{font-size:17px;margin:0;font-weight:600}
h2{font-size:17px;margin:0 0 2px;font-weight:600}
p{margin:0;color:var(--secondary);font-size:15px;overflow-wrap:anywhere}
.sum{font-size:40px;font-weight:700;letter-spacing:-.02em;margin:12px 0 10px;font-variant-numeric:tabular-nums;
white-space:nowrap}
.sum small{font-size:20px;font-weight:600}
section{background:var(--surface);border-radius:20px;padding:18px 16px;margin-top:16px}
button,.btn{font:inherit;color:inherit;border:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
button:focus-visible,.btn:focus-visible{outline:3px solid #0a84ff;outline-offset:2px}
.chip{background:var(--fill);border-radius:12px;padding:0 14px;min-height:44px;font-size:15px;font-weight:600}
.card{display:flex;align-items:center;gap:10px;width:100%;min-height:64px;padding:10px 0;background:none;
text-align:left;border-top:1px solid var(--line)}
.cards{margin-top:14px}
.card span{flex:1;min-width:0}
.card b{display:block;font-size:18px;font-variant-numeric:tabular-nums;white-space:nowrap}
.card i{font-style:normal;color:var(--secondary);font-size:14px}
.card em{font-style:normal;font-size:14px;font-weight:600;color:var(--secondary)}
.holder{border-top:1px solid var(--line);padding-top:12px}
.btn{display:flex;align-items:center;justify-content:center;width:100%;min-height:52px;border-radius:14px;
font-weight:600;text-decoration:none;margin-top:12px;padding:0 16px}
.main{background:var(--btn);color:var(--on)}
.soft{background:var(--fill);color:var(--label)}
.btn:disabled{opacity:.4;cursor:default}
#shot{display:none;width:100%;max-height:320px;object-fit:contain;border-radius:14px;margin-top:14px;
background:var(--fill)}
.err{color:#d70015;margin-top:12px;}.err:empty{display:none}
@media(prefers-color-scheme:dark){.err{color:#ff6961}}
.msg{padding-top:18vh}.msg h1{font-size:28px;letter-spacing:-.02em;margin-bottom:8px}.msg .btn{margin-top:24px}
[hidden]{display:none!important}
@media(max-width:359px){.card b{font-size:16px}.sum{font-size:34px}}
"""

JS = """
const T=JSON.parse(document.getElementById('tx').textContent),$=i=>document.getElementById(i);let img=null;
async function copy(v){try{await navigator.clipboard.writeText(v);return true}catch(e){
const a=document.createElement('textarea');a.value=v;a.style.position='fixed';a.style.opacity=0;
document.body.append(a);a.select();let ok=false;try{ok=document.execCommand('copy')}catch(e){}a.remove();return ok}}
document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=async()=>{const l=b.querySelector('em')||b;
if(!l.dataset.t)l.dataset.t=l.textContent;if(await copy(b.dataset.copy)){l.textContent=T.copied;
clearTimeout(b.t);b.t=setTimeout(()=>l.textContent=l.dataset.t,1800)}});
$('pick').onclick=()=>$('file').click();
$('file').onchange=e=>{const f=e.target.files[0];e.target.value='';if(!f)return;$('err').textContent='';
const u=URL.createObjectURL(f),i=new Image();
i.onload=()=>{const k=Math.min(1,1600/Math.max(i.width,i.height)),c=document.createElement('canvas');
c.width=Math.round(i.width*k);c.height=Math.round(i.height*k);const x=c.getContext('2d');
x.fillStyle='#fff';x.fillRect(0,0,c.width,c.height);x.drawImage(i,0,0,c.width,c.height);
img=c.toDataURL('image/jpeg',.85);URL.revokeObjectURL(u);$('shot').src=img;$('shot').style.display='block';
$('pick').textContent=T.other;$('send').disabled=false};
i.onerror=()=>{URL.revokeObjectURL(u);$('err').textContent=T.bad};i.src=u};
$('send').onclick=async()=>{if(!img)return;const b=$('send');b.disabled=true;b.textContent=T.sending;
$('err').textContent='';try{const r=await fetch('/api/pay/'+T.token+'/receipt',{method:'POST',
headers:{'Content-Type':'application/json'},body:JSON.stringify({image:img})});
if(r.ok){$('pay').hidden=true;$('done').hidden=false;scrollTo(0,0);return}
const d=await r.json().catch(()=>({}));$('err').textContent=typeof d.detail==='string'?d.detail:T.net}
catch(e){$('err').textContent=T.net}b.disabled=false;b.textContent=T.send};
"""


def _doc(lang: Lang, body: str) -> str:
    return (
        f'<!DOCTYPE html><html lang="{lang.value}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f"<title>{TEXTS[lang]['doc']}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>"
    )


def message_page(lang: Lang, key: str, bot_url: str) -> str:
    tx = TEXTS[lang]
    return _doc(
        lang,
        f'<header>SlideLab</header><div class="msg"><h1>{tx[key]}</h1><p>{tx[key + "_x"]}</p>'
        f'<a class="btn main" href="{html.escape(bot_url)}">{tx["back"]}</a></div>',
    )


def pay_page(
    lang: Lang,
    *,
    title: str,
    subtitle: str,
    amount: int,
    cards: list[tuple[str, str]],
    holder: str,
    token: str,
    bot_url: str,
) -> str:
    tx = TEXTS[lang]
    rows = "".join(
        f'<button class="card" data-copy="{html.escape("".join(number.split()))}"><span><b>{html.escape(number)}</b>'
        f"<i>{html.escape(label)}</i></span><em>{tx['copy']}</em></button>"
        for label, number in cards
    )
    name = f'<p class="holder">{tx["holder"]}: {html.escape(holder)}</p>' if holder else ""
    js_texts = {k: tx[k] for k in ("copied", "other", "send", "sending", "bad", "net")} | {"token": token}
    data = json.dumps(js_texts, ensure_ascii=False).replace("<", "\\u003c")
    return _doc(
        lang,
        f"""<header>SlideLab</header><div id="pay">
<h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p>
<div class="sum">{money(amount)} <small>{tx["sum"]}</small></div>
<button class="chip" data-copy="{amount}">{tx["copy_sum"]}</button>
<section><h2>{tx["s1"]}</h2><p>{tx["s1x"]}</p><div class="cards">{rows}</div>{name}</section>
<section><h2>{tx["s2"]}</h2><p>{tx["s2x"]}</p>
<input id="file" type="file" accept="image/*" hidden><img id="shot" alt="">
<button id="pick" class="btn soft">{tx["pick"]}</button>
<button id="send" class="btn main" disabled>{tx["send"]}</button>
<p id="err" class="err" role="alert"></p></section></div>
<div id="done" class="msg" hidden><h1>{tx["ok"]}</h1><p>{tx["ok_x"]}</p>
<a class="btn main" href="{html.escape(bot_url)}">{tx["back"]}</a></div>
<script type="application/json" id="tx">{data}</script><script>{JS}</script>""",
    )
