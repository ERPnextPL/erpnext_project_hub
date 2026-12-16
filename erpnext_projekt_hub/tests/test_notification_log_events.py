import frappe
from frappe.tests.utils import FrappeTestCase

from erpnext_projekt_hub.access import PROJEKT_HUB_ROLE, ensure_projekt_hub_role
from erpnext_projekt_hub.events.notification_log_events import before_insert

HUB_USER = "_test_notif_hub_member@example.com"
OTHER_USER = "_test_notif_outsider@example.com"


class TestAssignmentNotificationLink(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		ensure_projekt_hub_role()
		self.make_user(HUB_USER, "Projects User", PROJEKT_HUB_ROLE)
		self.make_user(OTHER_USER, "Projects User")
		self.task = frappe.get_doc({"doctype": "Task", "subject": "_Test notification link"}).insert()

	def tearDown(self):
		frappe.set_user("Administrator")

	@staticmethod
	def make_user(email, *roles):
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": email.split("@")[0],
					"send_welcome_email": 0,
				}
			).insert()
		frappe.get_doc("User", email).add_roles(*roles)

	def make_log(self, for_user):
		return frappe._dict(
			type="Assignment",
			document_type="Task",
			document_name=self.task.name,
			for_user=for_user,
			link=None,
		)

	def test_hub_user_gets_project_hub_link(self):
		log = self.make_log(HUB_USER)
		before_insert(log, "before_insert")
		self.assertIn("/project-hub/", log.link or "")
		self.assertIn(self.task.name, log.link)

	def test_user_without_hub_access_keeps_desk_link(self):
		log = self.make_log(OTHER_USER)
		before_insert(log, "before_insert")
		self.assertFalse(log.link)
