from django.db import migrations


def to_agents_of_people(apps, schema_editor):
    """Each agent of a review becomes an agent of the review's main author, with its account, keys and records."""
    ReviewAgent = apps.get_model("reviews", "ReviewAgent")
    Agent = apps.get_model("accounts", "Agent")
    for old in ReviewAgent.objects.select_related("review").order_by("pk"):
        Agent.objects.create(owner_id=old.review.author_id, user_id=old.user_id, name=old.name)
        old.review.co_authors.remove(old.user_id)


class Migration(migrations.Migration):

    dependencies = [
        ("reviews", "0062_snowballing_in_the_protocol"),
        ("accounts", "0005_agents_of_people"),
    ]

    operations = [
        migrations.RunPython(to_agents_of_people, migrations.RunPython.noop),
        migrations.DeleteModel(name="ReviewAgent"),
    ]
