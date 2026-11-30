from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from erpnext_projekt_hub.access import PROJEKT_HUB_ROLE
from erpnext_projekt_hub.api.project_hub import (
	create_timelog,
	delete_timelog,
	get_task_timelogs,
	update_timelog,
)
from erpnext_projekt_hub.overrides.timesheet import HubTimesheet
from erpnext_projekt_hub.tests.test_work_planning import make_employee

test_ignore = ["Task", "Timesheet"]


def create_task(subject):
	return frappe.get_doc({"doctype": "Task", "subject": subject}).insert(ignore_permissions=True)


def get_log(task_name, timelog_name):
	logs = get_task_timelogs(task_name)["timelogs"]
	return next(log for log in logs if log.timelog_name == timelog_name)


class TestTaskTimelogEdit(FrappeTestCase):
	"""Task Detail lets the author edit a time log only while its timesheet is a draft."""

	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.db.exists("Activity Type", "_Test Timelog Edit"):
			frappe.get_doc({"doctype": "Activity Type", "activity_type": "_Test Timelog Edit"}).insert(
				ignore_permissions=True
			)
		self.task = create_task("_Test Timelog Edit")
		self.log = create_timelog(
			task=self.task.name,
			hours=1,
			activity_type="_Test Timelog Edit",
			description="Initial entry",
			from_time="2026-10-01 08:00:00",
			to_time="2026-10-01 09:00:00",
		)

	def tearDown(self):
		frappe.set_user("Administrator")
		# Every test books the same slot, so a leftover timesheet would overlap the next one.
		frappe.db.rollback()

	def test_own_draft_entry_is_editable(self):
		log = get_log(self.task.name, self.log["timelog_name"])
		self.assertEqual(log.docstatus, 0)
		self.assertEqual(log.can_edit, 1)

	def test_update_draft_entry(self):
		update_timelog(
			self.log["timelog_name"],
			hours=2.5,
			description="Corrected entry",
			from_time="2026-10-01 08:00:00",
			to_time="2026-10-01 10:30:00",
		)

		log = get_log(self.task.name, self.log["timelog_name"])
		self.assertEqual(log.hours, 2.5)
		self.assertEqual(log.description, "Corrected entry")

	def test_submitted_entry_is_locked(self):
		frappe.get_doc("Timesheet", self.log["timesheet_name"]).submit()

		log = get_log(self.task.name, self.log["timelog_name"])
		self.assertEqual(log.can_edit, 0)
		with self.assertRaises(frappe.ValidationError):
			update_timelog(self.log["timelog_name"], hours=3)

	def _other_user(self):
		other_user = "_test_timelog_edit_other@example.com"
		if not frappe.db.exists("User", other_user):
			frappe.get_doc(
				{"doctype": "User", "email": other_user, "first_name": "Other", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.get_doc("User", other_user).add_roles("Projects User", PROJEKT_HUB_ROLE)
		return other_user

	def test_hub_only_user_can_create_edit_and_delete_own_time_log(self):
		"""A user holding only the Projekt HUB User role has no Timesheet doctype permission."""
		user = "_test_timelog_hub_only@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{"doctype": "User", "email": user, "first_name": "Hub", "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.get_doc("User", user).add_roles(PROJEKT_HUB_ROLE)
		self.assertFalse(frappe.has_permission("Timesheet", "create", user=user))

		frappe.set_user(user)
		log = create_timelog(
			task=self.task.name,
			hours=1,
			activity_type="_Test Timelog Edit",
			description="Hub only",
			from_time="2026-10-02 08:00:00",
			to_time="2026-10-02 09:00:00",
		)
		update_timelog(log["timelog_name"], hours=2, to_time="2026-10-02 10:00:00")
		self.assertEqual(get_log(self.task.name, log["timelog_name"]).hours, 2)

		delete_timelog(log["timelog_name"])
		self.assertFalse(frappe.db.exists("Timesheet Detail", log["timelog_name"]))

	def _task_in_project(self, project_manager=None):
		project = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": "_Test Timelog Visibility",
				"company": frappe.db.get_value("Company", {}, "name"),
				"project_manager": project_manager,
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Task", self.task.name, "project", project.name)
		return project

	def test_other_users_entry_is_hidden(self):
		other_user = self._other_user()
		self._task_in_project()

		frappe.set_user(other_user)
		result = get_task_timelogs(self.task.name)
		self.assertEqual(result["timelogs"], [])
		self.assertEqual(result["total_hours"], 0)

	def test_project_manager_sees_other_users_entries(self):
		other_user = self._other_user()
		self._task_in_project(project_manager=other_user)

		frappe.set_user(other_user)
		log = get_log(self.task.name, self.log["timelog_name"])
		self.assertEqual(log.can_edit, 0)

	def test_projects_manager_role_does_not_see_other_users_entries(self):
		other_user = self._other_user()
		frappe.get_doc("User", other_user).add_roles("Projects Manager")
		self._task_in_project()

		frappe.set_user(other_user)
		self.assertEqual(get_task_timelogs(self.task.name)["timelogs"], [])

	def test_system_manager_sees_other_users_entries(self):
		other_user = self._other_user()
		frappe.get_doc("User", other_user).add_roles("System Manager")
		self._task_in_project()

		frappe.set_user(other_user)
		log = get_log(self.task.name, self.log["timelog_name"])
		self.assertEqual(log.can_edit, 0)

	def test_entry_of_users_employee_is_visible_and_editable(self):
		other_user = self._other_user()
		employee = make_employee(other_user)
		frappe.db.set_value("Timesheet", self.log["timesheet_name"], "employee", employee)
		self._task_in_project()

		frappe.set_user(other_user)
		log = get_log(self.task.name, self.log["timelog_name"])
		self.assertEqual(log.can_edit, 1)

	def test_task_without_project_hides_other_users_entries(self):
		other_user = self._other_user()

		frappe.set_user(other_user)
		self.assertEqual(get_task_timelogs(self.task.name)["timelogs"], [])

	def test_system_manager_sees_entries_on_task_without_project(self):
		other_user = self._other_user()
		frappe.get_doc("User", other_user).add_roles("System Manager")

		frappe.set_user(other_user)
		get_log(self.task.name, self.log["timelog_name"])

	def test_submitting_timesheet_keeps_task_status(self):
		frappe.db.set_value("Task", self.task.name, "status", "Pending Review")

		frappe.get_doc("Timesheet", self.log["timesheet_name"]).submit()

		self.assertEqual(frappe.db.get_value("Task", self.task.name, "status"), "Pending Review")

	def test_timesheet_override_bypasses_permissions_only_for_linked_records(self):
		timesheet = MagicMock(spec=HubTimesheet)
		timesheet.time_logs = [
			frappe._dict(task="_Test linked task", project="_Test linked project"),
		]
		task = MagicMock()
		project = MagicMock()

		with patch(
			"erpnext_projekt_hub.overrides.timesheet.frappe.get_doc",
			side_effect=[task, project],
		):
			HubTimesheet.update_task_and_project(timesheet)

		task.save.assert_called_once_with(ignore_permissions=True)
		project.save.assert_called_once_with(ignore_permissions=True)
