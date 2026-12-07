import pytest

from apps.accounts.models import User
from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_login_page_renders(client):
    response = client.get("/accounts/login/")

    assert response.status_code == 200
    assert "Log in" in response.content.decode()


def test_signup_page_renders(client):
    response = client.get("/accounts/signup/")

    assert response.status_code == 200
    assert "Create your account" in response.content.decode()


def test_login_accepts_email_and_redirects(client):
    UserFactory(email="login@example.com", password="StrongPass123!")

    response = client.post(
        "/accounts/login/",
        {"username": "login@example.com", "password": "StrongPass123!"},
    )

    assert response.status_code == 302
    assert response.url == "/"


def test_signup_ignores_client_supplied_organization_id(client):
    foreign = OrganizationFactory(name="Foreign Organization")

    response = client.post(
        "/accounts/signup/",
        {
            "email": "new@example.com",
            "full_name": "New User",
            "organization_name": "New Organization",
            "password1": "StrongPass123!",
            "password2": "StrongPass123!",
            "organization_id": foreign.id,
            "organization": foreign.id,
        },
    )

    assert response.status_code == 302
    user = User.objects.get(email="new@example.com")
    assert user.memberships.count() == 1
    assert user.memberships.get().organization != foreign


def test_authenticated_user_is_redirected_away_from_signup(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.get("/accounts/signup/")

    assert response.status_code == 302
    assert response.url == "/"


def test_dashboard_ignores_organization_id_query_parameter(client):
    own = MembershipFactory()
    foreign = OrganizationFactory(name="Foreign Organization")
    client.force_login(own.user)

    response = client.get(f"/?organization_id={foreign.id}")

    content = response.content.decode()
    assert response.status_code == 200
    assert own.organization.name in content
    assert "Foreign Organization" not in content


def test_logout_requires_post_and_clears_session(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post("/accounts/logout/")

    assert response.status_code == 302
    assert response.url == "/accounts/login/"
    assert client.session.get("_auth_user_id") is None


def test_admin_user_pages_render_for_superuser(client):
    admin = UserFactory(is_staff=True, is_superuser=True)
    client.force_login(admin)

    changelist = client.get("/admin/accounts/user/")
    add_page = client.get("/admin/accounts/user/add/")

    assert changelist.status_code == 200
    assert add_page.status_code == 200
