# DVX Server Inventory: setup

The image file holds everything the portal needs. The server never has to reach the internet.
It is for 64-bit Intel or AMD servers. On Windows, Docker must be set to run Linux containers.

## 1. Load the image

Copy `dvx-inventory-1.0-amd64.tar.gz` to the server, then run this in the same folder:

    docker load -i dvx-inventory-1.0-amd64.tar.gz

## 2. Try it with sample data (optional)

    docker run -d --name dvx-demo -p 8081:8080 dvx-inventory:1.0 --demo

Open `http://SERVER-NAME:8081`. Sign in as `serverteam` or `obsolescence`; both use `demo-password`.
Sample support dates are for illustration, so check real ones with the vendor. To remove the demo:

    docker rm -fv dvx-demo

## 3. Start the portal

Put your time zone in place of `UTC`, for example `Asia/Singapore`. The report uses it to decide what "today" is.

    docker run -d --name dvx-inventory --restart unless-stopped -p 8080:8080 -e TZ=UTC -v dvx-inventory-data:/data dvx-inventory:1.0

(Or edit `docker-compose.yml` from the source zip and run `docker compose up -d`.)

Read the first administrator password:

    docker logs dvx-inventory

Open `http://SERVER-NAME:8080` from a laptop, sign in as `admin` and choose your own password. If a laptop
can't connect, ask for port 8080 to be allowed through the server's firewall.

## 4. Add your people

Under **Accounts**, add one account per person.

| Role | Can do |
|---|---|
| Server team | Add, change and delete columns, servers and components. Also sees the report. |
| Obsolescence manager | View servers and the report, make graphs, take extracts. Can't change anything. |
| Administrator | Everything, plus accounts. |

## Where the data is

Everything is in the Docker volume `dvx-inventory-data`, so it survives restarts and new versions.
Do not delete that volume.

- `inventory.json`: columns, servers and components
- `users.json`: accounts, with passwords hashed
- `changes.log`: who changed what, and when
- `backups/`: a copy of the inventory from before the first change in each hour, newest 60 kept,
  and one from before every column deletion

These backups are on the same server. Copy the data elsewhere regularly:

    docker cp dvx-inventory:/data ./dvx-backup

## Everyday tasks

Reset a forgotten password (prints a temporary one):

    docker exec dvx-inventory python app.py reset-password NAME

Install a new version: `docker load` the new file, `docker rm -f dvx-inventory`, then repeat the command in
step 3 with the new version number. The data stays.

## Turn on HTTPS (recommended before real use)

Without HTTPS, passwords cross your network unencrypted. Get a certificate for the server's name from your IT
team, put `cert.pem` and `key.pem` in a folder on the server, and add this to the command in step 3, before `dvx-inventory:1.0`:

    -v /path/to/that/folder:/certs:ro -e HTTPS_CERTIFICATE=/certs/cert.pem -e HTTPS_KEY=/certs/key.pem

Then open `https://SERVER-NAME:8080`. The portal runs as user 10001, which must be able to read both files.

## Change the code

`dvx-inventory-source.zip` holds the source. On a computer with internet access, build and save a new image:

    docker build --platform linux/amd64 -t dvx-inventory:1.1 .
    docker save dvx-inventory:1.1 | gzip > dvx-inventory-1.1-amd64.tar.gz

`python -m pytest` runs the tests (needs `pip install -r requirements.txt pytest`).

## Run it on a Mac with Docker Desktop

Use `dvx-inventory-1.0-arm64-mac.tar.gz`, which is for Apple silicon (M1 or later). It is the same portal as
the server image, but the two files are not interchangeable. Start Docker Desktop, then in Terminal:

    cd ~/Downloads
    docker load -i dvx-inventory-1.0-arm64-mac.tar.gz

If Safari has already unpacked the download, its name ends in `.tar`. Use that name; it loads the same way.

With sample data, at http://localhost:8081 (sign-ins are in step 2):

    docker run -d --name dvx-demo -p 127.0.0.1:8081:8080 dvx-inventory:1.0-arm64 --demo

With your own data, at http://localhost:8080 (the first password is in `docker logs dvx-inventory`):

    docker run -d --name dvx-inventory --restart unless-stopped -p 127.0.0.1:8080:8080 -e TZ=UTC -v dvx-inventory-data:/data dvx-inventory:1.0-arm64

`127.0.0.1` keeps it reachable from the Mac only. The Mac and the server each keep their own data.
