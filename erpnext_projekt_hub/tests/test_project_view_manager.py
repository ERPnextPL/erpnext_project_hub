import frappe
from frappe.tests.utils import FrappeTestCase

from erpnext_projekt_hub.api.project_hub import get_project_tasks

test_ignore = ["Project"]

MANAGER = "_test_view_manager@example.com"


class TestProjectViewManager(FrappeTestCase):
	"""The project view says who manages the project."""

	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.db.exists("User", MANAGER):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": MANAGER,
					"first_name": "Jan",
					"last_name": "Kierownik",
					"send_welcome_email": 0,
				}
			).insert()
		project = frappe.new_doc("Project")
		project.project_name = f"_Test View Manager {frappe.generate_hash(length=6)}"
		project.company = frappe.db.get_value("Company", {}, "name")
		self.project = project.insert().name

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_returns_the_manager_with_the_full_name(self):
		frappe.db.set_value("Project", self.project, "project_manager", MANAGER)

		project = get_project_tasks(self.project)["project"]

		self.assertEqual(project["project_manager"], MANAGER)
		self.assertEqual(project["project_manager_name"], "Jan Kierownik")

	def test_a_project_without_a_manager_names_nobody(self):
		project = get_project_tasks(self.project)["project"]

		self.assertFalse(project["project_manager"])
		# not the signed-in user, whom get_fullname() returns for an empty value
		self.assertIsNone(project["project_manager_name"])
