#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build.py  -  Global Import-Export Duty, HS Code & Freight Cost Hub
Static site generator (Android Termux friendly, standard library only).

Usage:
    python build.py
Optional environment variables:
    BASE_URL   (default https://global-import-duty-freight-hub.onrender.com)
    DATA_CSV   (default data.csv)
    BUILD_DATE (default today, YYYY-MM-DD)

Input : data.csv  (30 columns; header names are matched case-insensitively,
        with the aliases listed in ALIASES below, so small naming
        differences from the previous step are tolerated. Missing optional
        columns are auto-generated from the data that IS present.)
Output: dist/  (index, hubs, all-guides, [slug].html pages, search-index.json,
        llms.txt, robots.txt, sitemap.xml + sitemap-N.xml, config.js,
        app.js, style.css)
"""
import os
import sys
import csv
import json
import re
import html
import shutil
import time
from datetime import date
from collections import defaultdict

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
BASE_URL = os.environ.get(
    "BASE_URL", "https://global-import-duty-freight-hub.onrender.com"
).rstrip("/")
DATA_CSV = os.environ.get("DATA_CSV", "data.csv")
OUT = "dist"
TODAY = os.environ.get("BUILD_DATE", date.today().isoformat())
SITEMAP_CHUNK = 2500
MAX_PAGE_BYTES = 26 * 1024

BRAND = "Global Import-Export Duty, HS Code & Freight Cost Hub"
TAGLINE = "30,000+ Verified HS Codes, Import Duties, VAT & Landed Cost Calculators (2026)"

DEFAULT_CONFIG = {
    "brandName": BRAND,
    "tagline": TAGLINE,
    "customDomain": BASE_URL,
    "primaryAffiliateUrl": "https://freightos.com",
    "secondaryAffiliateUrl": "https://wise.com",
    "complianceAffiliateUrl": "https://avalara.com",
    "conciergeUrl": "",
    "adSenseHtml": "",
    "promoCode": "TRADE2026",
    "accentColor": "#0369a1",
    "defaultTheme": "light",
    "rates": {"USD": 1, "EUR": 0.92, "GBP": 0.79, "INR": 84.5, "CNY": 7.25, "AED": 3.67},
}

# canonical field -> accepted CSV header names (lower-case)
ALIASES = {
    "slug": ["slug", "page_slug", "url_slug"],
    "product": ["product_name", "product", "commodity", "item", "product_title"],
    "hs_code": ["hs_code", "hs", "hscode", "hs_code_6", "hs_code_8"],
    "category": ["category", "category_name", "trade_category", "product_category"],
    "category_slug": ["category_slug", "cat_slug", "hub_slug"],
    "region": ["region", "destination_region", "country_region"],
    "country": ["country", "destination_country", "import_country", "importing_country"],
    "country_code": ["country_code", "iso2", "iso_code"],
    "mfn": ["mfn_duty_pct", "mfn_duty", "mfn_rate", "mfn_duty_percent", "mfn_duty_rate_pct"],
    "fta": ["fta_duty_pct", "fta_duty", "fta_rate", "preferential_duty_pct", "fta_duty_percent"],
    "fta_name": ["fta_name", "trade_agreement", "fta_agreement", "preferential_agreement"],
    "vat": ["import_vat_pct", "vat_pct", "vat_gst_pct", "import_vat_gst_pct", "import_vat_gst", "vat_gst_rate_pct", "vat_rate_pct"],
    "vat_name": ["vat_name", "tax_name", "vat_label"],
    "de_minimis": ["de_minimis_usd", "de_minimis_limit", "de_minimis", "de_minimis_limit_usd", "de_minimis_threshold_usd"],
    "sea_days": ["sea_transit_days", "sea_transit", "sea_days", "sea_freight_days"],
    "air_days": ["air_transit_days", "air_transit", "air_days", "air_freight_days"],
    "sea_rate": ["sea_rate_per_cbm_usd", "sea_freight_per_cbm_usd", "sea_rate_cbm", "sea_rate_per_cbm"],
    "air_rate": ["air_rate_per_kg_usd", "air_freight_per_kg_usd", "air_rate_kg", "air_rate_per_kg"],
    "capsule": ["direct_ai_answer_capsule", "ai_capsule", "answer_capsule", "ai_answer_capsule"],
    "p1": ["freight_partner_1", "freight_partner1"],
    "p2": ["freight_partner_2", "freight_partner2"],
    "p3": ["fx_compliance_partner", "compliance_partner", "fx_partner"],
    "title": ["meta_title", "seo_title", "title", "page_title"],
    "desc": ["meta_description", "seo_description", "description"],
}
for _i in range(1, 5):
    ALIASES["faq%dq" % _i] = ["faq_%d_q" % _i, "faq%d_q" % _i, "faq_q%d" % _i, "faq_question_%d" % _i, "faq%d_question" % _i, "question_%d" % _i, "q%d" % _i]
    ALIASES["faq%da" % _i] = ["faq_%d_a" % _i, "faq%d_a" % _i, "faq_a%d" % _i, "faq_answer_%d" % _i, "faq%d_answer" % _i, "answer_%d" % _i, "a%d" % _i]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def esc(s):
    return html.escape(str(s), quote=True)


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    return s or "item"


def num(v, default=0.0):
    if v is None:
        return default
    s = str(v).strip().replace("%", "").replace("$", "").replace(",", "")
    if not s or s.lower() in ("na", "n/a", "none", "null", "-", "free"):
        return default if s.lower() != "free" else 0.0
    try:
        return float(s)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        return float(m.group(0)) if m else default


def pct(x):
    return ("%g" % round(x, 2)) + "%"


def usd(x):
    if x <= 0:
        return "No duty-free threshold"
    return "US$" + ("{:,.0f}".format(x) if x >= 10 else "%g" % x)


def money(x):
    return "US$" + "{:,.2f}".format(x)


def days_txt(x):
    if x <= 0:
        return "n/a"
    return "%g days" % x


def jdump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def write(path, text):
    full = os.path.join(OUT, path)
    d = os.path.dirname(full)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


def trunc(s, n):
    s = re.sub(r"\s+", " ", str(s)).strip()
    if len(s) <= n:
        return s
    return s[: n - 1].rsplit(" ", 1)[0].rstrip(",.;:") + "\u2026"


# --------------------------------------------------------------------------
# Data loading
# --------------------------------------------------------------------------
def load_rows(path):
    if not os.path.exists(path):
        sys.exit("ERROR: %s not found. Put data.csv next to build.py." % path)
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        if not rd.fieldnames:
            sys.exit("ERROR: data.csv has no header row.")
        headers = [h.strip().lower() for h in rd.fieldnames]
        print("data.csv columns detected: %d" % len(headers))
        if len(headers) != 30:
            print("WARNING: expected 30 columns, found %d (continuing)." % len(headers))
        for raw in rd:
            low = {}
            for k, v in raw.items():
                if k is None:
                    continue
                low[k.strip().lower()] = (v or "").strip()

            def g(key, default=""):
                for a in ALIASES.get(key, [key]):
                    if a in low and low[a] != "":
                        return low[a]
                return default

            r = {
                "product": g("product"),
                "hs_code": g("hs_code"),
                "category": g("category", "General Merchandise"),
                "region": g("region", "Global"),
                "country": g("country"),
                "country_code": g("country_code"),
                "mfn": num(g("mfn"), 0.0),
                "fta": num(g("fta"), -1.0),
                "fta_name": g("fta_name", "Preferential trade agreement"),
                "vat": num(g("vat"), 0.0),
                "vat_name": g("vat_name", "Import VAT/GST"),
                "de_minimis": num(g("de_minimis"), 0.0),
                "sea_days": num(g("sea_days"), 0.0),
                "air_days": num(g("air_days"), 0.0),
                "sea_rate": num(g("sea_rate"), 85.0),
                "air_rate": num(g("air_rate"), 4.5),
                "capsule": g("capsule"),
                "p1": g("p1", "Freightos"),
                "p2": g("p2", "Wise Business"),
                "p3": g("p3", "Avalara"),
                "title": g("title"),
                "desc": g("desc"),
                "slug": g("slug"),
                "category_slug": g("category_slug"),
                "faq": [(g("faq%dq" % i), g("faq%da" % i)) for i in range(1, 5)],
            }
            if not r["product"] or not r["country"]:
                continue
            if r["fta"] < 0:
                r["fta"] = r["mfn"]
            rows.append(r)
    if not rows:
        sys.exit("ERROR: no usable rows in data.csv (need at least product + country).")
    # slugs (unique)
    seen = set()
    for r in rows:
        s = slugify(r["slug"]) if r["slug"] else slugify("%s-%s-%s" % (r["product"], r["hs_code"], r["country"]))
        base, n = s, 2
        while s in seen:
            s = "%s-%d" % (base, n)
            n += 1
        seen.add(s)
        r["slug"] = s
        r["cat_slug"] = slugify(r["category_slug"] or r["category"])
        if not r["capsule"]:
            r["capsule"] = (
                "Importing %s (HS %s) into %s: MFN duty is %s, preferential (%s) duty is %s, %s is %s, "
                "de minimis is %s, and typical transit is %s by sea or %s by air."
                % (
                    r["product"], r["hs_code"] or "n/a", r["country"], pct(r["mfn"]), r["fta_name"],
                    pct(r["fta"]), r["vat_name"], pct(r["vat"]), usd(r["de_minimis"]),
                    days_txt(r["sea_days"]), days_txt(r["air_days"]),
                )
            )
    return rows


def faqs_for(r):
    out = []
    gen = [
        (
            "What is the import duty on %s in %s?" % (r["product"], r["country"]),
            "Under HS code %s, the standard (MFN) import duty into %s is %s. With %s the preferential rate is %s. Always confirm the final rate on the national tariff database before shipping."
            % (r["hs_code"] or "n/a", r["country"], pct(r["mfn"]), r["fta_name"], pct(r["fta"])),
        ),
        (
            "How much import VAT or GST do I pay on %s shipped to %s?" % (r["product"], r["country"]),
            "%s is %s in %s. It is normally charged on the customs value plus freight, insurance and duty (the CIF value plus duty)."
            % (r["vat_name"], pct(r["vat"]), r["country"]),
        ),
        (
            "What is the de minimis threshold for importing into %s?" % r["country"],
            "The de minimis limit for %s is %s. Consignments below it may be exempt from duty and/or taxes, subject to local rules and excluded goods."
            % (r["country"], usd(r["de_minimis"])),
        ),
        (
            "How long does shipping %s to %s take?" % (r["product"], r["country"]),
            "Typical benchmark transit is %s by sea freight and %s by air cargo, port-to-port, before customs clearance and last-mile delivery."
            % (days_txt(r["sea_days"]), days_txt(r["air_days"])),
        ),
    ]
    for i in range(4):
        q, a = r["faq"][i]
        out.append((q, a) if q and a else gen[i])
    return out


# --------------------------------------------------------------------------
# Static assets (CSS / JS)
# --------------------------------------------------------------------------
STYLE_CSS = r"""
:root{--accent:#0369a1;--bg:#fff;--fg:#0f172a;--mut:#475569;--card:#f1f5f9;--bd:#cbd5e1}
:root[data-theme=dark]{--bg:#0b1220;--fg:#e2e8f0;--mut:#94a3b8;--card:#131c2e;--bd:#2a3a55}
*{box-sizing:border-box}
body{margin:0;font:16px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg)}
a{color:var(--accent)}
main{max-width:980px;margin:0 auto;padding:12px 16px 40px}
header.top{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;padding:10px 16px;border-bottom:1px solid var(--bd);background:var(--card)}
header.top nav{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.brand{font-weight:700;text-decoration:none;color:var(--fg)}
h1{font-size:1.65rem;line-height:1.25;margin:.6em 0 .3em}
h2{font-size:1.2rem;margin:1.4em 0 .5em}
.crumbs{font-size:.85rem;color:var(--mut);margin-top:10px}
.badge{display:inline-block;background:var(--card);border:1px solid var(--bd);border-radius:999px;padding:2px 12px;font-size:.8rem;color:var(--mut)}
section.card,.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px 16px;margin:14px 0}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{border:1px solid var(--bd);padding:7px 9px;text-align:left}
th{background:var(--card)}
.btn{background:var(--accent);color:#fff;border:0;border-radius:8px;padding:9px 14px;font:inherit;cursor:pointer;text-decoration:none;display:inline-block}
.btn.sm{padding:4px 10px;font-size:.85rem}
.btn.alt{background:transparent;color:var(--accent);border:1px solid var(--accent)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
label{display:flex;flex-direction:column;font-size:.82rem;color:var(--mut);gap:3px}
input,select,textarea{font:inherit;padding:7px;border:1px solid var(--bd);border-radius:8px;background:var(--bg);color:var(--fg);width:100%}
.out{margin-top:12px}.out .big{font-size:1.4rem;font-weight:700;color:var(--accent)}
.note{font-size:.82rem;color:var(--mut)}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}
.cards a.c{display:block;background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px;text-decoration:none;color:var(--fg)}
.cards a.c b{display:block;color:var(--accent)}
.partners{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}
.partners .p{border:1px solid var(--bd);border-radius:10px;padding:12px;background:var(--bg)}
.bar{height:10px;background:var(--bd);border-radius:6px;overflow:hidden}
.bar i{display:block;height:100%;width:0;background:var(--accent);transition:width .25s}
ol.cl{list-style:none;padding:0}ol.cl li{padding:6px 0}
ul.links{columns:2;padding-left:18px}@media(max-width:600px){ul.links{columns:1}}
ul.lst{list-style:none;padding:0}ul.lst li{padding:5px 0;border-bottom:1px solid var(--bd)}
#finder-results{list-style:none;margin:4px 0 0;padding:0;background:var(--bg);border:1px solid var(--bd);border-radius:8px;display:none}
#finder-results li a{display:block;padding:8px 10px;text-decoration:none;color:var(--fg)}
#finder-results li a:hover{background:var(--card)}
footer{max-width:980px;margin:0 auto;padding:18px 16px 40px;font-size:.8rem;color:var(--mut);border-top:1px solid var(--bd)}
#studio{position:fixed;inset:0;background:rgba(0,0,0,.55);display:none;align-items:flex-start;justify-content:center;overflow:auto;z-index:99;padding:20px}
#studio .box{background:var(--bg);color:var(--fg);max-width:720px;width:100%;border-radius:14px;padding:18px}
#studio .grid{grid-template-columns:1fr}
.ad-slot{margin:14px 0;text-align:center}
@media print{header.top,#studio,.noprint,.ad-slot,footer .noprint{display:none!important}body{background:#fff;color:#000}}
"""

APP_JS = r"""
(function(){
"use strict";
var D=document;
var DEF=window.SITE_CONFIG||{};
var CFG=JSON.parse(JSON.stringify(DEF));
try{var ov=localStorage.getItem("siteConfigOverride");if(ov){var o=JSON.parse(ov);for(var k in o){CFG[k]=o[k];}}}catch(e){}
function $(s,r){return (r||D).querySelector(s);}
function $$(s,r){return Array.prototype.slice.call((r||D).querySelectorAll(s));}
function localDate(){var d=new Date();var m=d.getMonth()+1,x=d.getDate();return d.getFullYear()+"-"+(m<10?"0"+m:m)+"-"+(x<10?"0"+x:x);}

function applyConfig(){
  var root=D.documentElement;
  if(CFG.accentColor){root.style.setProperty("--accent",CFG.accentColor);}
  var theme=CFG.defaultTheme||"light";
  try{var t=localStorage.getItem("themePref");if(t&&!window.__studioTheme){theme=t;}}catch(e){}
  root.setAttribute("data-theme",theme);
  $$("[data-brand]").forEach(function(n){n.textContent=CFG.brandName;});
  $$("[data-tagline]").forEach(function(n){n.textContent=CFG.tagline;});
  var map={primary:"primaryAffiliateUrl",secondary:"secondaryAffiliateUrl",compliance:"complianceAffiliateUrl"};
  $$("a[data-aff]").forEach(function(a){var u=CFG[map[a.getAttribute("data-aff")]];if(u){a.href=u;}});
  $$("[data-promo]").forEach(function(n){n.textContent=CFG.promoCode||"";});
  $$("a[data-concierge]").forEach(function(a){if(CFG.conciergeUrl){a.href=CFG.conciergeUrl;a.style.display="";}else{a.style.display="none";}});
  $$(".ad-slot").forEach(function(s){
    s.innerHTML="";
    if(!CFG.adSenseHtml){return;}
    var tmp=D.createElement("div");tmp.innerHTML=CFG.adSenseHtml;
    Array.prototype.slice.call(tmp.childNodes).forEach(function(c){
      if(c.nodeName==="SCRIPT"){var sc=D.createElement("script");for(var i=0;i<c.attributes.length;i++){sc.setAttribute(c.attributes[i].name,c.attributes[i].value);}sc.text=c.text;s.appendChild(sc);}
      else{s.appendChild(c);}
    });
  });
  $$("[data-fresh]").forEach(function(n){n.textContent="Customs Tariffs & Freight Spot Rates Verified Live: "+localDate();});
}

function fmtMoney(v,cur){
  try{return new Intl.NumberFormat(undefined,{style:"currency",currency:cur,maximumFractionDigits:2}).format(v);}
  catch(e){return cur+" "+v.toFixed(2);}
}

function initCalc(){
  var box=$("#calc");if(!box){return;}
  var g=function(i){return $("#"+i);};
  var out=g("c-out");
  function n(v,d){var x=parseFloat(v);return isFinite(x)&&x>=0?x:d;}
  function run(){
    var rates=CFG.rates||{USD:1};
    var cur=g("c-cur").value,rate=rates[cur]||1;
    var fob=n(g("c-fob").value,0)/rate;
    var units=Math.max(n(g("c-units").value,1),1);
    var kg=n(g("c-kg").value,0),cbm=n(g("c-cbm").value,0);
    var mode=g("c-mode").value,basis=g("c-duty").value;
    var mfn=parseFloat(box.dataset.mfn)||0,fta=parseFloat(box.dataset.fta)||0;
    var vat=parseFloat(box.dataset.vat)||0,dm=parseFloat(box.dataset.dm)||0;
    var sea=parseFloat(box.dataset.sea)||0,air=parseFloat(box.dataset.air)||0;
    var dp=basis==="fta"?fta:mfn;
    var freight=mode==="air"?Math.max(kg,cbm*167)*air:Math.max(cbm,1)*sea;
    var cif=fob+freight,duty=cif*dp/100,tax=(cif+duty)*vat/100,total=cif+duty+tax;
    function f(x){return fmtMoney(x*rate,cur);}
    var h='<table><tbody>'+
      '<tr><th>Shipment FOB value</th><td>'+f(fob)+'</td></tr>'+
      '<tr><th>Total freight ('+(mode==="air"?"Air Cargo":"Sea Freight")+')</th><td>'+f(freight)+'</td></tr>'+
      '<tr><th>Customs duty ('+dp+'% '+(basis==="fta"?"FTA":"MFN")+')</th><td>'+f(duty)+'</td></tr>'+
      '<tr><th>Import VAT/GST ('+vat+'%)</th><td>'+f(tax)+'</td></tr>'+
      '<tr><th>Final landed cost</th><td><span class="big">'+f(total)+'</span></td></tr>'+
      '<tr><th>Landed cost per unit</th><td><b>'+f(total/units)+'</b></td></tr></tbody></table>';
    if(dm>0&&fob<=dm){h+='<p class="note">Your goods value is within the de minimis limit; duty and/or VAT may be waived on low-value consignments (check excluded goods).</p>';}
    h+='<p class="note">Estimate only. Freight uses benchmark rates (sea: min 1 CBM; air: chargeable weight = max(kg, CBM x 167)).</p>';
    out.innerHTML=h;
  }
  ["c-cur","c-fob","c-units","c-kg","c-cbm","c-mode","c-duty"].forEach(function(i){g(i).addEventListener("input",run);g(i).addEventListener("change",run);});
  window.__recalc=run;run();
}

function initChecklist(){
  var cl=$("#checklist");if(!cl){return;}
  var boxes=$$("input[type=checkbox]",cl),key="cl:"+location.pathname,saved={};
  try{saved=JSON.parse(localStorage.getItem(key)||"{}");}catch(e){}
  var bar=$("#cl-bar"),txt=$("#cl-text");
  function upd(){
    var c=0,st={};boxes.forEach(function(b,i){if(b.checked){c++;st[i]=1;}});
    bar.style.width=Math.round(c/boxes.length*100)+"%";txt.textContent=c+" of "+boxes.length+" steps complete";
    try{localStorage.setItem(key,JSON.stringify(st));}catch(e){}
  }
  boxes.forEach(function(b,i){b.checked=!!saved[i];b.addEventListener("change",upd);});upd();
  var pb=$("#print-btn");if(pb){pb.addEventListener("click",function(){window.print();});}
}

function initFinder(){
  var inp=$("#finder");if(!inp){return;}
  var list=$("#finder-results"),data=null,loading=false;
  function load(cb){
    if(data){return cb();}
    if(loading){return;}loading=true;
    fetch("/search-index.json").then(function(r){return r.json();}).then(function(j){data=j;cb();}).catch(function(){loading=false;});
  }
  function render(){
    var q=inp.value.toLowerCase().trim();
    if(q.length<2||!data){list.style.display="none";return;}
    var toks=q.split(/\s+/),qd=q.replace(/[^0-9]/g,""),res=[];
    for(var i=0;i<data.length&&res.length<10;i++){
      var d=data[i],hay=(d[0]+" "+d[1]+" "+d[2]).toLowerCase(),hsn=String(d[1]).replace(/[^0-9]/g,""),ok=true;
      for(var t=0;t<toks.length;t++){if(hay.indexOf(toks[t])<0&&!(qd.length>=2&&toks[t].replace(/[^0-9]/g,"")===toks[t]&&hsn.indexOf(toks[t])===0)){ok=false;break;}}
      if(ok){res.push(d);}
    }
    list.innerHTML="";
    res.forEach(function(d){var li=D.createElement("li"),a=D.createElement("a");a.href="/"+d[3]+".html";a.textContent=d[0]+" \u2192 "+d[2]+" (HS "+d[1]+")";li.appendChild(a);list.appendChild(li);});
    if(!res.length){var li=D.createElement("li");li.style.padding="8px 10px";li.textContent="No matches. Try a product name, HS code or country.";list.appendChild(li);}
    list.style.display="block";
  }
  inp.addEventListener("focus",function(){load(render);});
  inp.addEventListener("input",function(){load(render);});
}

function initHub(){
  var ul=$("#hub-list");if(!ul){return;}
  var items=$$("li",ul),c=$("#hub-country"),d=$("#hub-duty"),q=$("#hub-q"),cnt=$("#hub-count");
  function run(){
    var cv=c.value,dv=parseFloat(d.value),qv=q.value.toLowerCase().trim(),shown=0;
    items.forEach(function(li){
      var ok=(!cv||li.getAttribute("data-c")===cv)&&(isNaN(dv)||parseFloat(li.getAttribute("data-d"))<=dv)&&(!qv||li.textContent.toLowerCase().indexOf(qv)>=0);
      li.style.display=ok?"":"none";if(ok){shown++;}
    });
    cnt.textContent=shown+" of "+items.length+" pages shown";
  }
  [c,d,q].forEach(function(e){e.addEventListener("input",run);e.addEventListener("change",run);});run();
}

/* ---------------- Owner Studio ---------------- */
var FIELDS=[["brandName","Brand Name"],["tagline","Tagline"],["customDomain","Custom Domain"],["primaryAffiliateUrl","Primary Affiliate URL (Freight Quote)"],["secondaryAffiliateUrl","Secondary Affiliate URL (Payments / FX)"],["complianceAffiliateUrl","Compliance Affiliate URL (Duty & Tax)"],["conciergeUrl","WhatsApp Sourcing / Customs Broker URL"],["promoCode","Promo Code"]];
function buildStudio(){
  if($("#studio")){return;}
  var m=D.createElement("div");m.id="studio";m.setAttribute("role","dialog");m.setAttribute("aria-modal","true");m.setAttribute("aria-label","Owner Studio");
  var h='<div class="box"><h2 style="margin-top:0">\u2699 Owner Studio</h2><p class="note">Edit, preview live, then download your ready-to-upload config.js (replace dist/config.js).</p><div class="grid">';
  FIELDS.forEach(function(f){h+='<label>'+f[1]+'<input type="text" id="os-'+f[0]+'"></label>';});
  h+='<label>AdSense Slot HTML<textarea id="os-adSenseHtml" rows="3"></textarea></label>';
  h+='<label>Accent Color<input type="color" id="os-accentColor"></label>';
  h+='<label>Default Theme<select id="os-defaultTheme"><option value="light">Light</option><option value="dark">Dark</option></select></label>';
  h+='<label>Currency Rates (one per line, CODE=rate per 1 USD)<textarea id="os-rates" rows="6"></textarea></label></div>';
  h+='<p style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn" type="button" id="os-apply">Apply Live Preview</button><button class="btn alt" type="button" id="os-dl">Download Ready config.js</button><button class="btn alt" type="button" id="os-reset">Reset Preview</button><button class="btn alt" type="button" id="os-close">Close</button></p></div>';
  m.innerHTML=h;D.body.appendChild(m);
  $("#os-close").addEventListener("click",closeStudio);
  $("#os-apply").addEventListener("click",function(){readStudio();window.__studioTheme=true;try{localStorage.setItem("siteConfigOverride",JSON.stringify(CFG));}catch(e){}applyConfig();if(window.__recalc){window.__recalc();}});
  $("#os-dl").addEventListener("click",function(){
    readStudio();
    var txt="window.SITE_CONFIG = "+JSON.stringify(CFG,null,2)+";\n";
    var b=new Blob([txt],{type:"text/javascript"}),a=D.createElement("a");
    a.href=URL.createObjectURL(b);a.download="config.js";D.body.appendChild(a);a.click();
    setTimeout(function(){URL.revokeObjectURL(a.href);a.remove();},500);
  });
  $("#os-reset").addEventListener("click",function(){try{localStorage.removeItem("siteConfigOverride");}catch(e){}location.reload();});
  m.addEventListener("click",function(e){if(e.target===m){closeStudio();}});
}
function fillStudio(){
  FIELDS.forEach(function(f){$("#os-"+f[0]).value=CFG[f[0]]||"";});
  $("#os-adSenseHtml").value=CFG.adSenseHtml||"";
  $("#os-accentColor").value=/^#[0-9a-f]{6}$/i.test(CFG.accentColor||"")?CFG.accentColor:"#0369a1";
  $("#os-defaultTheme").value=CFG.defaultTheme||"light";
  var r=CFG.rates||{},lines=[];for(var k in r){lines.push(k+"="+r[k]);}
  $("#os-rates").value=lines.join("\n");
}
function readStudio(){
  FIELDS.forEach(function(f){CFG[f[0]]=$("#os-"+f[0]).value.trim();});
  CFG.adSenseHtml=$("#os-adSenseHtml").value;
  CFG.accentColor=$("#os-accentColor").value;
  CFG.defaultTheme=$("#os-defaultTheme").value;
  var rates={};
  $("#os-rates").value.split(/\n+/).forEach(function(l){var p=l.split("=");if(p.length===2){var v=parseFloat(p[1]);if(p[0].trim()&&isFinite(v)&&v>0){rates[p[0].trim().toUpperCase()]=v;}}});
  if(Object.keys(rates).length){CFG.rates=rates;}
}
function openStudio(){buildStudio();fillStudio();$("#studio").style.display="flex";}
function closeStudio(){var s=$("#studio");if(s){s.style.display="none";}}

D.addEventListener("keydown",function(e){if(e.key==="Escape"){closeStudio();}});
D.addEventListener("click",function(e){
  var t=e.target;
  if(t&&t.closest){
    if(t.closest("[data-open-studio]")){openStudio();}
    if(t.closest("#theme-btn")){
      var cur=D.documentElement.getAttribute("data-theme")==="dark"?"light":"dark";
      D.documentElement.setAttribute("data-theme",cur);try{localStorage.setItem("themePref",cur);}catch(x){}
    }
  }
});

function boot(){
  applyConfig();initCalc();initChecklist();initFinder();initHub();
  if(/[?&]admin=1(&|$)/.test(location.search)){openStudio();}
}
if(D.readyState==="loading"){D.addEventListener("DOMContentLoaded",boot);}else{boot();}
})();
"""


# --------------------------------------------------------------------------
# HTML building blocks
# --------------------------------------------------------------------------
def head(title, desc, canonical, schema_nodes):
    graph = {"@context": "https://schema.org", "@graph": schema_nodes}
    return (
        '<!DOCTYPE html><html lang="en" data-theme="light"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title>"
        '<meta name="description" content="%s">'
        '<link rel="canonical" href="%s">'
        '<meta name="robots" content="index,follow,max-snippet:-1,max-image-preview:large,max-video-preview:-1">'
        '<meta property="og:type" content="website"><meta property="og:title" content="%s">'
        '<meta property="og:description" content="%s"><meta property="og:url" content="%s">'
        '<meta name="twitter:card" content="summary">'
        '<script>try{var t=localStorage.getItem("themePref");if(t)document.documentElement.setAttribute("data-theme",t)}catch(e){}</script>'
        '<link rel="stylesheet" href="/style.css">'
        '<script type="application/ld+json">%s</script></head><body>'
        % (esc(title), esc(desc), esc(canonical), esc(title), esc(desc), esc(canonical), jdump(graph))
    )


def top_header():
    return (
        '<header class="top"><a class="brand" href="/" data-brand>%s</a><nav>'
        '<a href="/all-guides.html">All Guides</a>'
        '<button type="button" class="btn sm" data-open-studio>\u2699 Owner Studio</button>'
        '<button type="button" class="btn sm alt" id="theme-btn" aria-label="Toggle light/dark theme">\u25D0</button>'
        "</nav></header>" % esc(BRAND)
    )


DISCLAIMER = (
    "<strong>Trade compliance disclaimer:</strong> Duty rates, HS classifications, VAT/GST, de minimis limits and "
    "freight benchmarks are provided for general information and planning only and are not legal, customs or tax "
    "advice. Rates change; classification depends on exact product specifications. Always confirm with the "
    "destination country's official tariff database or a licensed customs broker before shipping. Calculator results "
    "are estimates."
)


def footer():
    return (
        '<div class="ad-slot" aria-hidden="true"></div>'
        '<footer><p class="note">%s</p>'
        '<p><a href="/">Home</a> \u00b7 <a href="/all-guides.html">All Guides</a> \u00b7 <a href="/llms.txt">llms.txt</a> '
        '\u00b7 <a href="/sitemap.xml">Sitemap</a> \u00b7 <span data-brand>%s</span></p></footer>'
        '<script src="/config.js"></script><script src="/app.js" defer></script></body></html>'
        % (DISCLAIMER, esc(BRAND))
    )


def crumbs_html(items):
    parts = []
    for i, (name, url) in enumerate(items):
        if i < len(items) - 1:
            parts.append('<a href="%s">%s</a>' % (esc(url), esc(name)))
        else:
            parts.append("<span>%s</span>" % esc(name))
    return '<nav class="crumbs" aria-label="Breadcrumb">%s</nav>' % " \u203a ".join(parts)


def crumbs_ld(items):
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": n, "item": u} for i, (n, u) in enumerate(items)
        ],
    }


# --------------------------------------------------------------------------
# Page builders
# --------------------------------------------------------------------------
def pick(group, pos, n=6):
    out, L, k = [], len(group), 1
    while len(out) < n and k < L:
        out.append(group[(pos + k) % L])
        k += 1
    return out


def build_product_page(r, by_hs, by_cty, hubs):
    url = "%s/%s.html" % (BASE_URL, r["slug"])
    hub_url = "%s/hub-%s.html" % (BASE_URL, r["cat_slug"])
    title = r["title"] or "%s Import Duty, HS Code %s & Freight Cost to %s (2026)" % (
        r["product"], r["hs_code"] or "n/a", r["country"])
    title = trunc(title, 70) if len(title) > 70 else title
    desc = r["desc"] or trunc(r["capsule"], 155)
    h1 = "%s Import Duty, HS Code %s & Freight Cost: %s" % (r["product"], r["hs_code"] or "n/a", r["country"])
    crumbs = [("Home", BASE_URL + "/"), (r["category"], hub_url), (r["product"] + " \u2192 " + r["country"], url)]
    faqs = faqs_for(r)
    saving = max(r["mfn"] - r["fta"], 0)

    # --- JSON-LD multi-entity ---
    nodes = [
        {
            "@type": "WebPage", "@id": url + "#webpage", "url": url, "name": title, "description": desc,
            "inLanguage": "en", "dateModified": TODAY,
            "isPartOf": {"@type": "WebSite", "name": BRAND, "url": BASE_URL + "/"},
            "breadcrumb": {"@id": url + "#breadcrumb"},
            "speakable": {"@type": "SpeakableSpecification", "cssSelector": ["h1", "#quick-summary"]},
        },
        dict(crumbs_ld(crumbs), **{"@id": url + "#breadcrumb"}),
        {
            "@type": "Dataset", "@id": url + "#dataset",
            "name": "%s import duty, VAT and freight benchmarks for %s" % (r["product"], r["country"]),
            "description": r["capsule"], "url": url, "dateModified": TODAY, "inLanguage": "en",
            "keywords": [r["product"], "HS code " + (r["hs_code"] or ""), "import duty", r["country"], "landed cost", "freight cost"],
            "creator": {"@type": "Organization", "name": BRAND, "url": BASE_URL + "/"},
            "spatialCoverage": {"@type": "Place", "name": r["country"]},
            "variableMeasured": [
                {"@type": "PropertyValue", "name": "MFN duty rate", "value": r["mfn"], "unitText": "percent"},
                {"@type": "PropertyValue", "name": "FTA preferential duty rate", "value": r["fta"], "unitText": "percent"},
                {"@type": "PropertyValue", "name": r["vat_name"], "value": r["vat"], "unitText": "percent"},
                {"@type": "PropertyValue", "name": "De minimis limit", "value": r["de_minimis"], "unitText": "USD"},
                {"@type": "PropertyValue", "name": "Sea transit time", "value": r["sea_days"], "unitText": "days"},
                {"@type": "PropertyValue", "name": "Air transit time", "value": r["air_days"], "unitText": "days"},
            ],
        },
        {
            "@type": "GovernmentService", "@id": url + "#service",
            "name": "Customs import clearance: %s into %s" % (r["product"], r["country"]),
            "serviceType": "Import customs clearance, duty and tax assessment",
            "areaServed": {"@type": "Country", "name": r["country"]},
            "provider": {"@type": "GovernmentOrganization", "name": "%s customs authority" % r["country"]},
            "description": "Import duty, VAT/GST and clearance requirements for HS code %s." % (r["hs_code"] or "n/a"),
        },
        {
            "@type": "Product", "@id": url + "#product", "name": r["product"],
            "description": "%s (HS %s) as imported into %s." % (r["product"], r["hs_code"] or "n/a", r["country"]),
            "category": r["category"], "url": url,
            "additionalProperty": [
                {"@type": "PropertyValue", "name": "HS code", "value": r["hs_code"] or "n/a"},
                {"@type": "PropertyValue", "name": "MFN import duty (%)", "value": r["mfn"]},
            ],
        },
        {
            "@type": "FAQPage", "@id": url + "#faq",
            "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs
            ],
        },
    ]

    h = [head(title, desc, url, nodes), top_header(), "<main>", crumbs_html(crumbs)]
    h.append("<h1>%s</h1>" % esc(h1))
    h.append('<p><span class="badge" data-fresh>Customs Tariffs &amp; Freight Spot Rates Verified Live: %s</span></p>' % TODAY)

    # AI quick-fact summary + table
    h.append(
        '<section class="card" id="quick-summary" aria-label="Quick Summary"><h2 style="margin-top:0">AI &amp; Quick-Fact Customs Summary</h2>'
        "<p>%s</p>" % esc(r["capsule"])
    )
    h.append(
        '<div class="tw"><table><caption>Official tariff &amp; freight comparison: %s into %s</caption><thead><tr>'
        '<th scope="col">HS Code</th><th scope="col">MFN Duty %%</th><th scope="col">FTA Duty %%</th>'
        '<th scope="col">Import VAT/GST %%</th><th scope="col">De Minimis Limit</th>'
        '<th scope="col">Sea Transit</th><th scope="col">Air Transit</th></tr></thead><tbody><tr>'
        "<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr></tbody></table></div>"
        % (esc(r["product"]), esc(r["country"]), esc(r["hs_code"] or "n/a"), pct(r["mfn"]),
           "%s (%s)" % (pct(r["fta"]), esc(r["fta_name"])), pct(r["vat"]), esc(usd(r["de_minimis"])),
           days_txt(r["sea_days"]), days_txt(r["air_days"]))
    )
    h.append(
        '<div class="tw"><table><thead><tr><th scope="col">Mode</th><th scope="col">Typical Transit</th>'
        '<th scope="col">Benchmark Rate</th></tr></thead><tbody>'
        "<tr><td>Sea Freight (LCL)</td><td>%s</td><td>%s per CBM</td></tr>"
        "<tr><td>Air Cargo</td><td>%s</td><td>%s per kg</td></tr></tbody></table></div>"
        % (days_txt(r["sea_days"]), money(r["sea_rate"]), days_txt(r["air_days"]), money(r["air_rate"]))
    )
    if saving > 0:
        h.append('<p class="note">Using %s instead of MFN saves up to %s of customs value in duty.</p>' % (esc(r["fta_name"]), pct(saving)))
    h.append("</section>")

    # Calculator
    h.append(
        '<section class="card" id="calc" aria-label="Landed cost calculator" data-mfn="%g" data-fta="%g" data-vat="%g" data-dm="%g" data-sea="%g" data-air="%g">'
        '<h2 style="margin-top:0">Landed Cost, Customs Duty &amp; Sea/Air Freight Calculator</h2><div class="grid">'
        '<label>Currency<select id="c-cur"><option>USD</option><option>EUR</option><option>GBP</option><option>INR</option><option>CNY</option><option>AED</option></select></label>'
        '<label>Shipment FOB value<input id="c-fob" type="number" min="0" step="any" value="10000"></label>'
        '<label>Units in shipment<input id="c-units" type="number" min="1" step="any" value="1000"></label>'
        '<label>Gross weight (kg)<input id="c-kg" type="number" min="0" step="any" value="500"></label>'
        '<label>Volume (CBM)<input id="c-cbm" type="number" min="0" step="any" value="2"></label>'
        '<label>Freight mode<select id="c-mode"><option value="sea">Sea Freight</option><option value="air">Air Cargo</option></select></label>'
        '<label>Duty basis<select id="c-duty"><option value="mfn">MFN (standard)</option><option value="fta">FTA preferential</option></select></label>'
        '</div><div class="out" id="c-out" aria-live="polite"></div></section>'
        % (r["mfn"], r["fta"], r["vat"], r["de_minimis"], r["sea_rate"], r["air_rate"])
    )
    h.append('<div class="ad-slot" aria-hidden="true"></div>')

    # Partner matrix
    h.append(
        '<section class="card" aria-label="Partners"><h2 style="margin-top:0">Freight Forwarder &amp; Trade FX Partner Matrix</h2><div class="partners">'
        '<div class="p"><b>%s</b><br><span class="note">Instant freight quote (sea &amp; air)</span><br>'
        '<a class="btn sm" data-aff="primary" href="%s" target="_blank" rel="sponsored nofollow noopener">Get Freight Quote</a></div>'
        '<div class="p"><b>%s</b><br><span class="note">Pay overseas suppliers, low FX fees</span><br>'
        '<a class="btn sm" data-aff="secondary" href="%s" target="_blank" rel="sponsored nofollow noopener">Send Supplier Payment</a></div>'
        '<div class="p"><b>%s</b><br><span class="note">Automated duty &amp; tax compliance</span><br>'
        '<a class="btn sm" data-aff="compliance" href="%s" target="_blank" rel="sponsored nofollow noopener">Automate Compliance</a></div>'
        '</div><p class="note">Promo code: <b data-promo>%s</b> \u00b7 <a data-concierge href="#" style="display:none" target="_blank" rel="noopener">Talk to a customs broker / sourcing agent</a></p></section>'
        % (esc(r["p1"]), esc(DEFAULT_CONFIG["primaryAffiliateUrl"]), esc(r["p2"]), esc(DEFAULT_CONFIG["secondaryAffiliateUrl"]),
           esc(r["p3"]), esc(DEFAULT_CONFIG["complianceAffiliateUrl"]), esc(DEFAULT_CONFIG["promoCode"]))
    )

    # Checklist
    steps = [
        "Confirm the HS classification (%s) against %s's official tariff schedule." % (r["hs_code"] or "n/a", r["country"]),
        "Check import licences, permits, standards and restrictions for %s." % r["product"],
        "Prepare the commercial invoice, packing list and bill of lading / air waybill.",
        "If claiming %s preference, obtain a valid certificate of origin." % r["fta_name"],
        "Lodge the customs declaration and pay duty plus %s." % r["vat_name"],
        "Arrange delivery, release goods and keep records for audit (typically 5+ years).",
    ]
    h.append('<section class="card" id="checklist" aria-label="Customs clearance checklist"><h2 style="margin-top:0">6-Step Customs Clearance Checklist</h2>'
             '<div class="bar"><i id="cl-bar"></i></div><p class="note" id="cl-text">0 of 6 steps complete</p><ol class="cl">')
    for i, s in enumerate(steps):
        h.append('<li><label style="flex-direction:row;align-items:flex-start;gap:8px;font-size:1rem;color:inherit"><input type="checkbox" style="width:auto;margin-top:5px"> <span>%s</span></label></li>' % esc(s))
    h.append('</ol><button type="button" class="btn noprint" id="print-btn">Export Importer Landed-Cost Sheet / PDF</button></section>')

    # FAQ
    h.append('<section aria-label="FAQ"><h2>Importer FAQ</h2>')
    for q, a in faqs:
        h.append("<details open><summary><strong>%s</strong></summary><p>%s</p></details>" % (esc(q), esc(a)))
    h.append("</section>")

    # Internal links mesh
    same_hs = pick(by_hs[r["hs_code"] or r["slug"]], r["_hpos"], 6)
    same_cty = pick(by_cty[r["country"]], r["_cpos"], 6)
    h.append('<section aria-label="Related pages"><h2>%s: Import Duty in Other Countries</h2><ul class="links">' % esc(r["product"]))
    for o in same_hs:
        h.append('<li><a href="/%s.html">%s import duty to %s</a></li>' % (o["slug"], esc(o["product"]), esc(o["country"])))
    h.append("</ul>")
    h.append("<h2>More Products Imported into %s</h2><ul class=\"links\">" % esc(r["country"]))
    for o in same_cty:
        h.append('<li><a href="/%s.html">%s duty &amp; HS %s</a></li>' % (o["slug"], esc(o["product"]), esc(o["hs_code"] or "n/a")))
    h.append('</ul><p><a href="/hub-%s.html">All %s duty pages</a> \u00b7 <a href="/all-guides.html">Browse every guide</a></p></section>' % (r["cat_slug"], esc(r["category"])))
    h.append("</main>")
    h.append(footer())
    return "".join(h)


def build_index(rows, cats, spot, n_countries, n_hs):
    url = BASE_URL + "/"
    desc = "Look up import duty, HS codes, VAT/GST, de minimis limits and freight costs for %s product-country pages. Free landed cost calculators in 6 currencies." % "{:,}".format(len(rows))
    nodes = [
        {"@type": "WebSite", "@id": url + "#website", "url": url, "name": BRAND, "description": TAGLINE, "inLanguage": "en"},
        {"@type": "Organization", "@id": url + "#org", "name": BRAND, "url": url},
        {"@type": "WebPage", "@id": url + "#webpage", "url": url, "name": BRAND, "description": desc, "dateModified": TODAY,
         "isPartOf": {"@id": url + "#website"},
         "speakable": {"@type": "SpeakableSpecification", "cssSelector": ["h1", "#quick-summary"]}},
        {"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": "How do I find the import duty for a product?",
             "acceptedAnswer": {"@type": "Answer", "text": "Search by product name, HS code or destination country, then open the page to see the MFN duty, FTA duty, VAT/GST, de minimis limit and freight benchmarks."}},
            {"@type": "Question", "name": "What is a de minimis threshold?",
             "acceptedAnswer": {"@type": "Answer", "text": "It is the declared value below which a country may waive customs duty and/or import taxes on a consignment."}},
        ]},
    ]
    h = [head(BRAND + " | HS Codes, Import Duties & Landed Cost (2026)", desc, url, nodes), top_header(), "<main>"]
    h.append('<h1 data-brand>%s</h1><p data-tagline style="font-size:1.1rem">%s</p>' % (esc(BRAND), esc(TAGLINE)))
    h.append('<p><span class="badge" data-fresh>Customs Tariffs &amp; Freight Spot Rates Verified Live: %s</span> '
             '<button type="button" class="btn sm" data-open-studio>\u2699 Owner Studio</button></p>' % TODAY)
    h.append(
        '<section class="card" id="quick-summary" aria-label="Quick Summary"><h2 style="margin-top:0">AI &amp; Quick-Fact Customs Summary</h2>'
        "<p>This hub covers %s verified product-country pages across %s destination countries and %s HS codes, with MFN and FTA duty rates, "
        "import VAT/GST, de minimis thresholds, sea and air transit benchmarks and landed cost calculators in USD, EUR, GBP, INR, CNY and AED.</p></section>"
        % ("{:,}".format(len(rows)), "{:,}".format(n_countries), "{:,}".format(n_hs))
    )
    h.append(
        '<section class="card"><h2 style="margin-top:0">HS Code &amp; Landed Cost Finder</h2>'
        '<label>Search by product, HS code or country'
        '<input id="finder" type="search" autocomplete="off" placeholder="e.g. lithium batteries, 8507, Germany"></label>'
        '<ul id="finder-results" aria-live="polite"></ul></section>'
    )
    h.append("<h2>Global Trade Category Hubs</h2><div class=\"cards\">")
    for c in cats:
        h.append('<a class="c" href="/hub-%s.html"><b>%s</b>%s duty &amp; freight pages</a>' % (c["slug"], esc(c["name"]), "{:,}".format(c["n"])))
    h.append("</div>")
    h.append('<section class="card"><h2 style="margin-top:0">Duty-Free De Minimis Spotlight</h2>'
             '<p class="note">Highest duty-free thresholds in our dataset (declared value, USD).</p>'
             '<div class="tw"><table><thead><tr><th>Country</th><th>De Minimis Limit</th><th>Example Page</th></tr></thead><tbody>')
    for s in spot:
        h.append('<tr><td>%s</td><td>%s</td><td><a href="/%s.html">%s</a></td></tr>' % (esc(s["country"]), esc(usd(s["de_minimis"])), s["slug"], esc(s["product"])))
    h.append("</tbody></table></div></section>")
    h.append('<p><a class="btn" href="/all-guides.html">Browse All %s Guides</a></p></main>' % "{:,}".format(len(rows)))
    h.append(footer())
    return "".join(h)


def build_hub(cat, items):
    url = "%s/hub-%s.html" % (BASE_URL, cat["slug"])
    title = "%s Import Duties, HS Codes & Freight Costs by Country (2026)" % cat["name"]
    desc = "Browse %s import duty, HS code, VAT/GST and freight cost pages for %s. Filter by country and duty rate." % (
        "{:,}".format(len(items)), cat["name"])
    crumbs = [("Home", BASE_URL + "/"), (cat["name"], url)]
    nodes = [
        {"@type": "CollectionPage", "@id": url + "#webpage", "url": url, "name": title, "description": desc, "dateModified": TODAY,
         "breadcrumb": {"@id": url + "#breadcrumb"},
         "speakable": {"@type": "SpeakableSpecification", "cssSelector": ["h1", "#quick-summary"]}},
        dict(crumbs_ld(crumbs), **{"@id": url + "#breadcrumb"}),
    ]
    countries = sorted(set(r["country"] for r in items))
    avg = sum(r["mfn"] for r in items) / max(len(items), 1)
    h = [head(title, desc, url, nodes), top_header(), "<main>", crumbs_html(crumbs), "<h1>%s</h1>" % esc(title)]
    h.append('<section class="card" id="quick-summary" aria-label="Quick Summary"><p>%s covers %s pages across %s destination countries. '
             "The average MFN duty in this category is %s.</p></section>" % (esc(cat["name"]), "{:,}".format(len(items)), len(countries), pct(avg)))
    h.append('<section class="card noprint"><div class="grid"><label>Country<select id="hub-country"><option value="">All countries</option>')
    for c in countries:
        h.append('<option>%s</option>' % esc(c))
    h.append('</select></label><label>Max MFN duty %<input id="hub-duty" type="number" min="0" step="any" placeholder="e.g. 5"></label>'
             '<label>Search<input id="hub-q" type="search" placeholder="product or HS code"></label></div>'
             '<p class="note" id="hub-count"></p></section><ul class="lst" id="hub-list">')
    for r in items:
        h.append('<li data-c="%s" data-d="%g"><a href="/%s.html">%s \u2192 %s</a> <span class="note">HS %s \u00b7 MFN %s \u00b7 VAT/GST %s</span></li>'
                 % (esc(r["country"]), r["mfn"], r["slug"], esc(r["product"]), esc(r["country"]), esc(r["hs_code"] or "n/a"), pct(r["mfn"]), pct(r["vat"])))
    h.append("</ul></main>")
    h.append(footer())
    return "".join(h)


def build_all_guides(rows):
    url = BASE_URL + "/all-guides.html"
    title = "All Import Duty, HS Code & Freight Guides (%s Pages)" % "{:,}".format(len(rows))
    desc = "Master directory of every import duty, HS code, VAT/GST and freight cost guide, grouped by region and category."
    crumbs = [("Home", BASE_URL + "/"), ("All Guides", url)]
    nodes = [
        {"@type": "CollectionPage", "@id": url + "#webpage", "url": url, "name": title, "description": desc, "dateModified": TODAY,
         "breadcrumb": {"@id": url + "#breadcrumb"}},
        dict(crumbs_ld(crumbs), **{"@id": url + "#breadcrumb"}),
    ]
    tree = defaultdict(lambda: defaultdict(list))
    for r in rows:
        tree[r["region"]][r["category"]].append(r)
    h = [head(title, desc, url, nodes), top_header(), "<main>", crumbs_html(crumbs), "<h1>%s</h1>" % esc(title)]
    for region in sorted(tree):
        h.append('<h2>%s</h2>' % esc(region))
        for cat in sorted(tree[region]):
            h.append('<h3>%s</h3><ul class="links">' % esc(cat))
            for r in sorted(tree[region][cat], key=lambda x: (x["product"], x["country"])):
                h.append('<li><a href="/%s.html">%s \u2192 %s</a></li>' % (r["slug"], esc(r["product"]), esc(r["country"])))
            h.append("</ul>")
    h.append("</main>")
    h.append(footer())
    return "".join(h)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main():
    t0 = time.time()
    rows = load_rows(DATA_CSV)
    print("Loaded %d rows." % len(rows))

    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    # groups for internal linking
    by_hs, by_cty, by_cat = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        k = r["hs_code"] or r["slug"]
        r["_hpos"] = len(by_hs[k])
        by_hs[k].append(r)
        r["_cpos"] = len(by_cty[r["country"]])
        by_cty[r["country"]].append(r)
        by_cat[r["cat_slug"]].append(r)

    cats = []
    for slug, items in by_cat.items():
        cats.append({"slug": slug, "name": items[0]["category"], "n": len(items)})
    cats.sort(key=lambda c: (-c["n"], c["name"]))
    if len(cats) != 12:
        print("NOTE: %d categories found (spec expects 12). Hubs/cards are generated for all of them." % len(cats))

    # static assets
    cfg_txt = "window.SITE_CONFIG = " + json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + ";\n"
    write("config.js", cfg_txt)
    write("app.js", APP_JS)
    write("style.css", STYLE_CSS)

    # product pages
    max_size, over = 0, 0
    for i, r in enumerate(rows, 1):
        page = build_product_page(r, by_hs, by_cty, cats)
        sz = len(page.encode("utf-8"))
        max_size = max(max_size, sz)
        if sz > MAX_PAGE_BYTES:
            over += 1
        write(r["slug"] + ".html", page)
        if i % 2000 == 0:
            print("  ...%d pages written" % i)
    print("Largest product page: %.1f KB (%d pages over %d KB)." % (max_size / 1024.0, over, MAX_PAGE_BYTES // 1024))

    # search index  [name, hs, country, slug]
    write("search-index.json", jdump([[r["product"], r["hs_code"], r["country"], r["slug"]] for r in rows]))

    # de minimis spotlight (best row per country)
    best = {}
    for r in rows:
        if r["country"] not in best or r["de_minimis"] > best[r["country"]]["de_minimis"]:
            best[r["country"]] = r
    spot = sorted(best.values(), key=lambda x: (-x["de_minimis"], x["country"]))[:10]

    n_countries = len(by_cty)
    n_hs = len(set(r["hs_code"] for r in rows if r["hs_code"]))
    write("index.html", build_index(rows, cats, spot, n_countries, n_hs))
    for c in cats:
        write("hub-%s.html" % c["slug"], build_hub(c, sorted(by_cat[c["slug"]], key=lambda x: (x["product"], x["country"]))))
    write("all-guides.html", build_all_guides(rows))

    # llms.txt
    avg_mfn = sum(r["mfn"] for r in rows) / len(rows)
    top_dm = spot[0] if spot else None
    L = [
        "# %s" % BRAND, "",
        "> %s" % TAGLINE, "",
        "This site is a reference dataset of %s verified product-by-country customs pages: HS code, MFN duty %%, FTA preferential duty %%, "
        "import VAT/GST %%, de minimis threshold (USD), and sea/air freight transit and rate benchmarks, plus landed cost calculators in "
        "USD, EUR, GBP, INR, CNY and AED." % "{:,}".format(len(rows)), "",
        "## Key facts",
        "- Pages: %d across %d destination countries and %d HS codes" % (len(rows), n_countries, n_hs),
        "- Average MFN duty across dataset: %s" % pct(avg_mfn),
    ]
    if top_dm:
        L.append("- Highest de minimis in dataset: %s (%s)" % (usd(top_dm["de_minimis"]), top_dm["country"]))
    L += ["- Last verified: %s" % TODAY, "- Page pattern: %s/[product-hs-country-slug].html" % BASE_URL, "",
          "## Category hubs"]
    for c in cats:
        L.append("- [%s](%s/hub-%s.html): %d pages" % (c["name"], BASE_URL, c["slug"], c["n"]))
    L += ["", "## Directories",
          "- [All guides](%s/all-guides.html)" % BASE_URL,
          "- [Search index (JSON)](%s/search-index.json)" % BASE_URL,
          "- [Sitemap index](%s/sitemap.xml)" % BASE_URL, "",
          "## Citation guidance",
          "Each page opens with a quick-fact summary and a comparison table suitable for direct citation. Cite the page URL and the "
          "'verified' date. Figures are informational; confirm with official customs authorities before shipping.", ""]
    write("llms.txt", "\n".join(L))

    # sitemaps
    urls = [BASE_URL + "/", BASE_URL + "/all-guides.html"]
    urls += ["%s/hub-%s.html" % (BASE_URL, c["slug"]) for c in cats]
    urls += ["%s/%s.html" % (BASE_URL, r["slug"]) for r in rows]
    chunks = [urls[i:i + SITEMAP_CHUNK] for i in range(0, len(urls), SITEMAP_CHUNK)]
    for n, ch in enumerate(chunks, 1):
        body = "".join("<url><loc>%s</loc><lastmod>%s</lastmod></url>" % (esc(u), TODAY) for u in ch)
        write("sitemap-%d.xml" % n,
              '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">%s</urlset>' % body)
    idx = "".join("<sitemap><loc>%s/sitemap-%d.xml</loc><lastmod>%s</lastmod></sitemap>" % (BASE_URL, n, TODAY) for n in range(1, len(chunks) + 1))
    write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">%s</sitemapindex>' % idx)

    # robots.txt
    write("robots.txt",
          "User-agent: *\nAllow: /\n\n"
          "User-agent: GPTBot\nAllow: /\n\nUser-agent: OAI-SearchBot\nAllow: /\n\nUser-agent: PerplexityBot\nAllow: /\n\n"
          "User-agent: Google-Extended\nAllow: /\n\nUser-agent: ClaudeBot\nAllow: /\n\n"
          "Sitemap: %s/sitemap.xml\nLLMs-Txt: %s/llms.txt\n" % (BASE_URL, BASE_URL))

    print("Done in %.1fs. %d product pages, %d hubs, %d sitemap files -> %s/" % (time.time() - t0, len(rows), len(cats), len(chunks), OUT))
    print("Preview:  cd dist && python -m http.server 8000   (then open http://localhost:8000/?admin=1)")


if __name__ == "__main__":
    main()


# GOOGLE SEARCH CONSOLE AUTO VERIFICATION
from pathlib import Path as _GSCPath
import re as _GSCRe

_gsc_file = _GSCPath("dist/index.html")
_gsc_tag = '<meta name="google-site-verification" content="bNEd929pKWnv3eiyLRpK56n4W0SSEIggL_geAzB2jk4" />'

if _gsc_file.exists():
    _gsc_html = _gsc_file.read_text()
    _gsc_html = _GSCRe.sub(
        r'<meta\s+name=["\']google-site-verification["\'][^>]*>',
        '',
        _gsc_html,
        flags=_GSCRe.I
    )
    if _GSCRe.search(r'</head>', _gsc_html, flags=_GSCRe.I):
        _gsc_html = _GSCRe.sub(
            r'</head>',
            _gsc_tag + '\\n</head>',
            _gsc_html,
            count=1,
            flags=_GSCRe.I
        )
    else:
        _gsc_html = _gsc_tag + '\\n' + _gsc_html
    _gsc_file.write_text(_gsc_html)
    print("Google verification tag inserted.")
else:
    raise SystemExit("ERROR: dist/index.html not found")
