Copy of CPython's xml/etree/ElementTree.py and ElementPath.py (Python Software Foundation License).
Decky Loader's bundled Python does not ship `xml.etree`, which `dbus_next` imports. `dbus_next` is patched to fall back to
this copy (see the try/except around `import xml.etree.ElementTree as ET`). Only serialization is needed here.
