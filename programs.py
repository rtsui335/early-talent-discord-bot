"""Named US programs that can be missed by internship-title keyword searches."""
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup


WATCHES = (
    ("EY", "Expedition EY", "https://usearlycareers.ey.com/", "ey"),
    ("EY", "Expedition EY", "https://career.cornell.edu/?s=Expedition+EY", "ey-university"),
    ("Goldman Sachs", "Possibilities Series", "https://www.goldmansachs.com/careers/students/programs-and-internships/americas/possibilities-series", "goldman"),
    ("Goldman Sachs", "Emerging Leaders Series", "https://www.goldmansachs.com/careers/students/programs-and-internships/americas/emerging-leaders-series", "goldman"),
    ("Jane Street", "SEE", "https://www.janestreet.com/join-jane-street/programs-and-events/see/", "jane"),
    ("Jane Street", "INSIGHT", "https://www.janestreet.com/join-jane-street/programs-and-events/insight/", "jane"),
    ("Optiver", "FutureFocus: Tech", "https://www.optiver.com/join-us/jobs/technology/chicago/futurefocus-tech-2027/", "optiver"),
)
EY_HOSTS = {"ey.com", "www.ey.com", "go.ey.com", "usearlycareers.ey.com", "globaleysurvey.ey.com"}
CLOSED = re.compile(
    r"applications? (?:are |is |are now |is now )?(?:closed|not open|not yet open)"
    r"|(?:no longer|not currently) accepting|application closed|survey is closed"
    r"|now closed|position (?:has been|is) filled",
    re.I,
)
APPLY = re.compile(r"\b(?:apply|application form|interest form|register)\b", re.I)


def host(url):
    p = urlsplit(url)
    return p.hostname if p.scheme == "https" and not p.username and not p.password else None


def fetch(url, allowed):
    response = requests.get(url, timeout=18)
    response.raise_for_status()
    if host(response.url) not in allowed:
        raise ValueError("Unexpected source domain")
    return BeautifulSoup(response.text, "html.parser")


def main_section(soup):
    return soup.find("main") or soup.find(id="main-content") or soup.body or soup


def candidates(soup, source_url, name, year, kind):
    """Return verified-heading apply-link candidates, not generic employer links."""
    main = main_section(soup)
    cycle = str(year)
    if not re.search(rf"\b{year}\b", main.get_text(" ", strip=True)):
        return []
    if kind != "jane" and CLOSED.search(main.get_text(" ", strip=True)):
        return []
    found = []
    for a in main.find_all("a", href=True):
        label = a.get_text(" ", strip=True)
        href = urljoin(source_url, a["href"])
        destination = host(href)
        path = urlsplit(href).path.lower()
        if kind.startswith("ey"):
            # Only a current named listing or a named employer form; a generic
            # Apply button elsewhere on the employer site does not count.
            if (name.lower() in label.lower() and cycle in label
                    and (destination in EY_HOSTS or destination == "career.cornell.edu")):
                found.append(href)
        elif kind == "goldman" and APPLY.search(label):
            if destination in {"www.goldmansachs.com", "goldmansachs.com", "higher.gs.com", "goldmansachs.tal.net"}:
                found.append(href)
        elif kind == "jane" and APPLY.search(label) and destination == "www.janestreet.com":
            if path.startswith(f"/apply-{name.lower()}") and re.search(r"-nyc(?:/|$)", path):
                found.append(href)
        elif kind == "optiver" and APPLY.search(label):
            if destination in {"www.optiver.com", "optiver.com"} and f"futurefocus-tech-{year}/apply" in path:
                found.append(href)
    return list(dict.fromkeys(found))


def check_watch(watch, year):
    company, name, url, kind = watch
    allowed_source = EY_HOSTS if kind == "ey" else {host(url)}
    soup = fetch(url, allowed_source)
    urls = candidates(soup, url, name, year, kind)
    for apply_url in urls:
        if kind.startswith("ey"):
            if host(apply_url) == "career.cornell.edu":
                detail = main_section(fetch(apply_url, {"career.cornell.edu"}))
                if f"{name} {year}".lower() not in detail.get_text(" ", strip=True).lower():
                    continue
                forms = [
                    urljoin(apply_url, a["href"]) for a in detail.find_all("a", href=True)
                    if host(urljoin(apply_url, a["href"])) in EY_HOSTS
                    and re.search(r"interest form|expedition|^apply$", a.get_text(" ", strip=True), re.I)
                ]
            else:
                forms = [apply_url]
            for form in forms:
                checked = main_section(fetch(form, EY_HOSTS))
                form_text = checked.get_text(" ", strip=True)
                # A redirect, historic mention, or blank Qualtrics shell is
                # not proof of an open current-cycle form.
                if name.lower() in form_text.lower() and str(year) in form_text and not CLOSED.search(form_text) and checked.find("form"):
                    return opportunity(company, name, year, form, "Virtual / US")
            continue
        allowed_apply = {host(apply_url)}
        if kind == "optiver":
            allowed_apply |= {"optiver.com", "www.optiver.com", "boards.greenhouse.io", "job-boards.greenhouse.io"}
        target = main_section(fetch(apply_url, allowed_apply))
        if CLOSED.search(target.get_text(" ", strip=True)):
            continue
        if kind in {"goldman", "jane"} and not target.find("form"):
            # Closed or generic recruiting pages should not be announced.
            continue
        if kind == "optiver" and not re.search(r"futurefocus|greenhouse", str(target), re.I):
            continue
        return opportunity(company, name, year, apply_url, "Chicago, US" if kind == "optiver" else "US")
    return None


def opportunity(company, name, year, link, location):
    return {"company": company, "role": f"{name} {year}", "location": location,
            "link": link, "program_key": f"{company.lower()}:{name.lower()}:{year}"}


def collect_programs(year):
    def run(watch):
        try:
            return check_watch(watch, year)
        except (requests.RequestException, ValueError):
            print(f"WARNING: Could not verify {watch[0]} {watch[1]} at {host(watch[2])}.")
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [job for job in pool.map(run, WATCHES) if job]
