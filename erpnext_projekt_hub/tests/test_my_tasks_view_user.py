import frappe
from frappe.tests.utils import FrappeTestCase

from erpnext_projekt_hub.access import PROJEKT_HUB_ROLE
from erpnext_projekt_hub.api import project_hub

MANAGER = "_test_my_tasks_manager@example.com"
WORKER = "_test_my_tasks_worker@example.com"
OTHER = "_test_my_tasks_other@example.com"


def make_user(email, *roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0]}).insert(
			ignore_permissions=True
		)
	frappe.get_doc("User", email).add_roles(*roles)


class TestMyTasksViewUser(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		make_user(MANAGER, PROJEKT_HUB_ROLE, "Projects User", "Projects Manager")
		make_user(WORKER, PROJEKT_HUB_ROLE, "Projects User")
		make_user(OTHER, PROJEKT_HUB_ROLE, "Projects User")
		self.task = frappe.get_doc({"doctype": "Task", "subject": "_Test My Tasks View User"}).insert()
		frappe.db.set_value("Task", self.task.name, "_assign", frappe.as_json([WORKER]))

	def tearDown(self):
		frappe.set_user("Administrator")

	def names(self, **kwargs):
		return [task.name for task in project_hub.get_my_tasks(**kwargs)["tasks"]]

	def test_manager_sees_the_tasks_of_another_user(self):
		frappe.set_user(MANAGER)
		self.assertNotIn(self.task.name, self.names())
		self.assertIn(self.task.name, self.names(user=WORKER))
		self.assertTrue(project_hub.get_task_viewer_context()["can_view_others"])

	def test_employee_cannot_see_the_tasks_of_another_user(self):
		frappe.set_user(OTHER)
		self.assertFalse(project_hub.get_task_viewer_context()["can_view_others"])
		self.assertRaises(frappe.PermissionError, project_hub.get_my_tasks, user=WORKER)
		self.assertRaises(frappe.PermissionError, project_hub.get_my_tasks_projects, user=WORKER)

	def test_passing_yourself_lists_your_own_tasks(self):
		frappe.set_user(WORKER)
		self.assertIn(self.task.name, self.names(user=WORKER))

	def test_manager_cannot_pick_a_user_outside_projekt_hub(self):
		frappe.set_user(MANAGER)
		self.assertRaises(frappe.ValidationError, project_hub.get_my_tasks, user="Guest")
