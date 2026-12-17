import uuid

import factory

from apps.accounts.tests.factories import OrganizationFactory
from apps.api.models import APIKey


class APIKeyFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = APIKey

    organization = factory.SubFactory(OrganizationFactory)
    name = factory.Sequence(lambda n: f"Key {n}")
    prefix = "aap_testkey"
    key_hash = factory.LazyFunction(lambda: APIKey.hash_key(f"aap_{uuid.uuid4().hex}"))
