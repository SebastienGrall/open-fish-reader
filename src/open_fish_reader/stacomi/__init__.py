"""Export des passages vers une base STACOMI (contrôle des migrations, PostgreSQL).

``plan`` construit les opérations et lots à écrire (sans base) ; ``database``
lit les dispositifs et écrit le plan avec psycopg. Sans Qt.
"""
