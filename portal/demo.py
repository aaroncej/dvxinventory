"""Sample data for trying the portal. Check any date against the vendor before relying on it."""
import random

PRODUCTS = {  # name: (type, vendor, [(version, end of support)])
    "Windows Server": ("Operating system", "Microsoft", [("2012 R2", "2023-10-10"), ("2016", "2027-01-12"), ("2019", "2029-01-09"), ("2022", "2031-10-14")]),
    "Red Hat Enterprise Linux": ("Operating system", "Red Hat", [("7", "2024-06-30"), ("8", "2029-05-31"), ("9", "2032-05-31")]),
    "SQL Server": ("Database", "Microsoft", [("2016", "2026-07-14"), ("2017", "2027-10-12"), ("2019", "2030-01-08")]),
    "PostgreSQL": ("Database", "PostgreSQL", [("13", "2025-11-13"), ("14", "2026-11-12"), ("15", "2027-11-11"), ("16", "2028-11-09")]),
    "Apache Tomcat": ("Middleware", "Apache", [("9.0", "2027-03-31"), ("10.1", "")]),
    "Node.js": ("Runtime", "OpenJS", [("20", "2026-04-30"), ("22", "2027-04-30")]),
    ".NET": ("Runtime", "Microsoft", [("8", "2026-11-10"), ("10", "2028-11-14")]),
    "Python": ("Runtime", "PSF", [("3.10", "2026-10-31"), ("3.11", "2027-10-31")]),
    "Payroll portal": ("Application", "In-house", [("4.2", "2027-06-30"), ("5.0", "")]),
    "Document archive": ("Application", "In-house", [("2.8", "2027-02-28")]),
}


def fill(app):
    store, users = app.extensions["store"], app.extensions["users"]
    if not users.all():
        users.create("demoadmin", "admin", "demo-password", False)
        users.create("serverteam", "editor", "demo-password", False)
        users.create("obsolescence", "viewer", "demo-password", False)
    if store.read()["servers"]:
        return
    rnd = random.Random(7)
    for n in range(1, 41):
        win = rnd.random() < .55
        env = rnd.choices(["Production", "UAT", "Development", "DR"], [5, 2, 2, 1])[0]
        s = store.add_server("demo", {
            "hostname": f"DVX-{env[:3].upper()}-{n:03}", "ip_address": f"10.20.{n // 20}.{n + 10}",
            "environment": env, "location": rnd.choice(["Data centre A", "Data centre B", "Branch"]),
            "owner": rnd.choice(["Infrastructure", "Finance IT", "HR IT", "Web team"]),
            "status": "Decommissioned" if n % 17 == 0 else "Standby" if env == "DR" else "Active",
            "warranty_end": rnd.choice(["", "", "2027-02-15", "2027-09-30", "2028-06-30"])})
        names = ["Windows Server" if win else "Red Hat Enterprise Linux"]
        names += rnd.sample(["SQL Server", ".NET", "Document archive", "Payroll portal"] if win else
                            ["PostgreSQL", "Apache Tomcat", "Node.js", "Python", "Payroll portal"], rnd.randint(1, 3))
        for name in names:
            type, vendor, versions = PRODUCTS[name]
            version, eos = rnd.choice(versions)
            store.add_component("demo", s["id"], {"name": name, "type": type, "vendor": vendor,
                                                  "version": version, "end_of_support": eos})
