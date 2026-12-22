{
    "name": "HETA Documents",
    "version": "1.0",
    "license": "LGPL-3",
    "author": "HETA",
    "depends": ["heta_access", "web"],
    "application": True,
    "data": ["menu.xml"],
    "assets": {"web.assets_backend": ["heta_documents/static/src/*"]},
}
