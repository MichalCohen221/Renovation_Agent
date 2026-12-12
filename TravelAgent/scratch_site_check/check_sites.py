"""Plain-HTTP reachability check for Israeli benefit-club sites (read-only GETs)."""
import sys, os, re, csv, html
sys.path.insert(0, '.')
try:
    import core  # noqa: F401  (Netfree TLS fix)
    CORE = "ok"
except Exception as e:
    CORE = f"failed: {type(e).__name__}: {e}"
import httpx
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

URLS = """https://www.leonardo-hotels.co.il
https://www.leonardo-hotels.com/tiberias/leonardo-plaza-tiberias
https://www.fattal.co.il
https://www.isracard.co.il
https://www.max.co.il
https://www.cal-online.co.il
https://www.htzone.co.il
https://www.htzone.co.il/search?q=%D7%9C%D7%90%D7%95%D7%A0%D7%A8%D7%93%D7%95
https://www.hvr.co.il
https://hot.co.il
https://www.behatsdaa.org.il
https://www.extramembers.co.il
https://www.ima.org.il/yahadclub/
https://www.360itu.org.il
https://www.kranot.org.il
https://www.tov.org.il
https://www.hist.org.il
https://www.yoter.co.il
https://www.yours.co.il
https://adif.org.il
https://www.uniq-club.co.il
https://www.istudent.co.il
https://www.allclub.co.il
https://www.club50.co.il
https://easy.co.il/en/list/Leonardo-Hotels?c2=28488
https://easy.co.il/en/list/Leonardo-Hotels?c2=31448
https://easy.co.il/list/Hotels?c2=29354""".split()

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "he-IL,he;q=0.9,en;q=0.8",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
HERE = os.path.dirname(os.path.abspath(__file__))


def visible_text(body: str) -> str:
    b = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", body)
    b = re.sub(r"(?s)<[^>]+>", " ", b)
    return re.sub(r"\s+", " ", html.unescape(b)).strip()


def signals(body: str) -> str:
    low = body.lower()
    out = []
    for name, pat in [("cloudflare-challenge", r"cf-challenge|challenge-platform|just a moment|cf_chl"),
                      ("captcha", r"captcha|recaptcha|hcaptcha"),
                      ("netfree", r"netfree|נטפרי"),
                      ("incapsula/imperva", r"incapsula|_incap_|imperva"),
                      ("akamai", r"akamai|ak_bmsc"),
                      ("access-denied", r"access denied|403 forbidden|request blocked")]:
        if re.search(pat, low):
            out.append(name)
    return ";".join(out)


robots_cache = {}

def robots_disallows_root(client, url):
    host = urlparse(url)
    key = f"{host.scheme}://{host.netloc}"
    if key in robots_cache:
        return robots_cache[key]
    try:
        r = client.get(key + "/robots.txt")
        if r.status_code != 200:
            res = f"n/a ({r.status_code})"
        else:
            rp = RobotFileParser()
            rp.parse(r.text.splitlines())
            res = "yes" if not rp.can_fetch("*", key + "/") else "no"
    except Exception as e:
        res = f"err {type(e).__name__}"
    robots_cache[key] = res
    return res


def snippets_for(text, n=3, width=200):
    out = []
    for m in re.finditer(r"לאונרדו|leonardo", text, re.I):
        s = max(0, m.start() - width // 2)
        snip = text[s:s + width]
        if not any(snip[:60] in o for o in out):
            out.append(snip)
        if len(out) >= n:
            break
    return out


def main():
    print("import core:", CORE)
    rows, snip_blocks = [], []
    with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=20.0) as client:
        for url in URLS:
            row = {"url": url, "status": "", "final_url": "", "bytes": "", "visible_chars": "",
                   "leonardo": "", "fattal": "", "js_shell": "", "login_hint": "",
                   "robots_disallow_root": "", "signals": "", "title": ""}
            try:
                r = client.get(url)
                body = r.text
                vt = visible_text(body)
                low = body.lower()
                row.update(
                    status=r.status_code, final_url=str(r.url), bytes=len(r.content),
                    visible_chars=len(vt),
                    leonardo="Y" if re.search(r"לאונרדו|leonardo", body, re.I) else "",
                    fattal="Y" if re.search(r"פתאל|fattal", body, re.I) else "",
                    js_shell="Y" if (len(vt) < 3000 or "enable javascript" in low) else "",
                    login_hint="Y" if re.search(r"התחבר|כניסה למנויים|login", body, re.I) else "",
                    signals=signals(body),
                    title=(lambda m: re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()[:80] if m else "")(
                        re.search(r"(?is)<title[^>]*>(.*?)</title>", body)),
                )
                if r.status_code == 200 and row["leonardo"]:
                    sn = snippets_for(vt)
                    if sn:
                        snip_blocks.append(f"=== {url}\n" + "\n---\n".join(sn) + "\n")
                    else:
                        snip_blocks.append(f"=== {url}\n(match only in markup/scripts, not visible text)\n")
            except Exception as e:
                row["status"] = f"{type(e).__name__}: {str(e)[:120]}"
            row["robots_disallow_root"] = robots_disallows_root(client, url)
            rows.append(row)
            print(f"{str(row['status'])[:40]:40} {url}", flush=True)

    with open(os.path.join(HERE, "results.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    with open(os.path.join(HERE, "snippets.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(snip_blocks) or "(no snippets)\n")

    print("\nstatus | bytes | vis | Leo | Fat | JS | login | robots/ | signals | url -> final")
    for r in rows:
        fin = r["final_url"] if r["final_url"] and r["final_url"].rstrip("/") != r["url"].rstrip("/") else ""
        print(f"{str(r['status'])[:30]} | {r['bytes']} | {r['visible_chars']} | {r['leonardo']} | {r['fattal']} | "
              f"{r['js_shell']} | {r['login_hint']} | {r['robots_disallow_root']} | {r['signals']} | "
              f"{r['url']}{' -> ' + fin if fin else ''} | {r['title']}")


if __name__ == "__main__":
    main()
