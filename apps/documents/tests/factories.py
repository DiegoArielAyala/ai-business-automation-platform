import factory

from apps.accounts.tests.factories import OrganizationFactory, UserFactory
from apps.documents.models import Document, DocumentChunk


class DocumentFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Document

    organization = factory.SubFactory(OrganizationFactory)
    name = factory.Sequence(lambda n: f"document-{n}.txt")
    file_type = Document.FileType.TXT
    size_bytes = 100
    content = factory.Faker("paragraph")
    created_by = factory.SubFactory(UserFactory)


class DocumentChunkFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = DocumentChunk

    document = factory.SubFactory(DocumentFactory)
    organization = factory.LazyAttribute(lambda chunk: chunk.document.organization)
    chunk_index = factory.Sequence(lambda index: index)
    content = factory.Faker("paragraph")
