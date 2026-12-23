# Creates the pgvector extension in the public schema when PGVECTOR_ENABLED
# is true. Does nothing when it is false. See zango.core.pgvector.

from django.db import migrations


def create_extension(apps, schema_editor):
    from zango.core.pgvector import ensure_extension

    ensure_extension(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0006_tenantmodel_auth_config"),
    ]

    operations = [
        # Reverse is a no-op: apps' vector tables depend on the extension.
        migrations.RunPython(create_extension, migrations.RunPython.noop),
    ]
