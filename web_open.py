"""Double-clicked from the desktop: opens the vault's web page, already signed in."""
import subprocess

import web

subprocess.run(("/usr/bin/open", "http://127.0.0.1:%d/#code=%s" % (web.PORT, web.new_code(web.APP))), check=True)
