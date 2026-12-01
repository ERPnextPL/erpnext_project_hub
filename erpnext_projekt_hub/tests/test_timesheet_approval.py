from unittest.mock import patch

import frappe
from frappe import _
from frappe.model.workflow import WorkflowTransitionError, apply_workflow
from frappe.tests.utils import FrappeTestCase

from erpnext_projekt_hub import timesheet_approval as approval
from erpnext_projekt_hub.access import PROJEKT_HUB_ROLE
from erpnext_projekt_hub.api.project_hub import (
	approve_timesheet_for_project_manager,
	create_timelog,
	get_my_timelogs,
	get_task_timelogs,
	get_timesheets_to_approve,
	send_timelog_for_approval,
	send_timesheets_for_approval,
	update_timelog,
	withdraw_timesheets_from_approval,
)

test_ignore = ["Task", "Timesheet", "Project"]

EMPLOYEE = "_test_ts_employee@example.com"
APPROVER = "_test_ts_approver@example.com"  # Projects Manager
MANAGER = "_test_ts_manager@example.com"  # Timesheet Manager
PROJECT_MANAGER = "_test_ts_project_manager@example.com"  # Project Manager (kierownik projektu)
SYSADMIN = "_test_ts_sysadmin@example.com"  # System Manager only
SENDMAIL = "erpnext_projekt_hub.timesheet_approval.frappe.sendmail"
HAS_EMAIL_ACCOUNT = "erpnext_projekt_hub.timesheet_approval._has_outgoing_email_account"


def ensure_user(email, first_name, *roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": first_name, "send_welcome_email": 0}
		).insert()
	frappe.get_doc("User", email).add_roles(PROJEKT_HUB_ROLE, *roles)


def act(user, timesheet_name, action):
	frappe.set_user(user)
	return apply_workflow(frappe.get_doc("Timesheet", timesheet_name), action)


def set_notifications(**flags):
	"""Projekt HUB Settings: e.g. email_on_approved=1, bell_on_rejected=0 (rolled back in tearDown)."""
	for fieldname, value in flags.items():
		frappe.db.set_single_value("Projekt HUB Settings", fieldname, value)


def recipients_of(sendmail):
	return [user for call in sendmail.call_args_list for user in call.kwargs["recipients"]]


class TestTimesheetApproval(FrappeTestCase):
	"""Draft -> Pending Approval -> Approved / Rejected, with the server-side guards."""

	def setUp(self):
		frappe.set_user("Administrator")
		approval.setup()
		ensure_user(EMPLOYEE, "Employee", "Projects User")
		ensure_user(APPROVER, "Approver", "Projects Manager")
		ensure_user(MANAGER, "Manager", approval.TIMESHEET_MANAGER)
		ensure_user(PROJECT_MANAGER, "Project Lead", approval.PROJECT_MANAGER)
		ensure_user(SYSADMIN, "Admin", "System Manager")
		if not frappe.db.exists("Activity Type", "_Test Approval"):
			frappe.get_doc({"doctype": "Activity Type", "activity_type": "_Test Approval"}).insert()

		# The project manager is who gets asked to approve the project's hours.
		project = frappe.new_doc("Project")
		project.project_name = "_Test Timesheet Approval"
		project.company = frappe.db.get_value("Company", {}, "name")
		project.project_manager = APPROVER
		project.insert()
		self.task = frappe.get_doc(
			{"doctype": "Task", "subject": "_Test Approval", "project": project.name}
		).insert()

		frappe.set_user(EMPLOYEE)
		self.log = self.log_hours("2026-10-05 08:00:00", "2026-10-05 10:00:00")
		self.timesheet = self.log["timesheet_name"]

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def log_hours(self, from_time, to_time):
		return create_timelog(
			task=self.task.name,
			hours=2,
			activity_type="_Test Approval",
			description="Work",
			from_time=from_time,
			to_time=to_time,
		)

	def state(self):
		return frappe.db.get_value(
			"Timesheet", self.timesheet, ["workflow_state", "docstatus", "status"], as_dict=True
		)

	def send_and_reject(self, reason="Wrong project"):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		approval.reject_timesheet(self.timesheet, reason)

	def test_new_timesheet_starts_as_draft(self):
		self.assertEqual(self.state().workflow_state, approval.DRAFT)
		self.assertEqual(self.state().docstatus, 0)

	def test_approval_submits_and_keeps_billing_status(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		self.assertEqual(self.state().workflow_state, approval.PENDING)
		self.assertTrue(frappe.db.get_value("Timesheet", self.timesheet, "approval_requested_on"))

		act(APPROVER, self.timesheet, approval.APPROVE)

		state = self.state()
		self.assertEqual((state.workflow_state, state.docstatus), (approval.APPROVED, 1))
		# status keeps tracking billing
		self.assertEqual(state.status, "Submitted")
		self.assertEqual(frappe.db.get_value("Timesheet", self.timesheet, "reviewed_by"), APPROVER)

	def test_project_manager_queue_and_approval(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		frappe.set_user(APPROVER)
		queue = get_timesheets_to_approve(project=self.task.project)
		item = next(item for item in queue["items"] if item["name"] == self.timesheet)
		self.assertEqual(item["employee_name"], "Employee")
		self.assertEqual(item["entries"][0]["task"], self.task.name)

		approve_timesheet_for_project_manager(self.timesheet)
		state = frappe.db.get_value(
			"Timesheet", self.timesheet, ["workflow_state", "docstatus"], as_dict=True
		)
		self.assertEqual((state.workflow_state, state.docstatus), (approval.APPROVED, 1))

	def test_employee_cannot_approve(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		with self.assertRaises(WorkflowTransitionError):
			act(EMPLOYEE, self.timesheet, approval.APPROVE)

	def test_reject_requires_reason(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		with self.assertRaises(frappe.ValidationError):
			apply_workflow(frappe.get_doc("Timesheet", self.timesheet), approval.REJECT)
		with self.assertRaises(frappe.ValidationError):
			approval.reject_timesheet(self.timesheet, "   ")
		self.assertEqual(self.state().workflow_state, approval.PENDING)

	def test_rejection_stores_reason_and_employee_resubmits(self):
		self.send_and_reject("Hours belong to another project")

		doc = frappe.get_doc("Timesheet", self.timesheet)
		self.assertEqual(doc.workflow_state, approval.REJECTED)
		self.assertEqual(doc.rejection_reason, "Hours belong to another project")
		self.assertEqual(doc.reviewed_by, APPROVER)
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{
					"reference_doctype": "Timesheet",
					"reference_name": self.timesheet,
					"comment_type": "Comment",
					"content": ["like", "%Hours belong to another project%"],
				},
			)
		)

		# the employee corrects the hours and sends them again
		frappe.set_user(EMPLOYEE)
		update_timelog(self.log["timelog_name"], hours=1.5, to_time="2026-10-05 09:30:00")
		act(EMPLOYEE, self.timesheet, approval.RESUBMIT)

		doc.reload()
		self.assertEqual(doc.workflow_state, approval.PENDING)
		self.assertFalse(doc.rejection_reason)
		self.assertFalse(doc.reviewed_by)

	def test_pending_timesheet_is_locked_for_employee(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		frappe.set_user(EMPLOYEE)
		log = next(
			log
			for log in get_task_timelogs(self.task.name)["timelogs"]
			if log.timelog_name == self.log["timelog_name"]
		)
		self.assertEqual(log.can_edit, 0)
		with self.assertRaises(frappe.ValidationError):
			update_timelog(self.log["timelog_name"], hours=3)

		doc = frappe.get_doc("Timesheet", self.timesheet)
		doc.time_logs[0].description = "Changed while waiting"
		with self.assertRaises(frappe.ValidationError):
			doc.save()

		# the approver may still correct it
		frappe.set_user(APPROVER)
		doc = frappe.get_doc("Timesheet", self.timesheet)
		doc.time_logs[0].description = "Corrected by approver"
		doc.save()

	def test_plain_submit_is_blocked(self):
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Timesheet", self.timesheet).submit()

		# not even with the state set by hand: Draft -> Approved is no transition
		doc = frappe.get_doc("Timesheet", self.timesheet)
		doc.workflow_state = approval.APPROVED
		with self.assertRaises(frappe.ValidationError):
			doc.submit()
		self.assertEqual(self.state().docstatus, 0)

	def test_only_timesheet_manager_cancels(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		act(APPROVER, self.timesheet, approval.APPROVE)

		frappe.set_user(APPROVER)
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc("Timesheet", self.timesheet).cancel()

		act(MANAGER, self.timesheet, approval.CANCEL)
		state = self.state()
		self.assertEqual((state.workflow_state, state.docstatus), (approval.CANCELLED, 2))

	def test_new_hours_do_not_join_a_pending_timesheet(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		frappe.set_user(EMPLOYEE)
		log = self.log_hours(frappe.utils.now(), frappe.utils.now())

		self.assertNotEqual(log["timesheet_name"], self.timesheet)
		self.assertEqual(
			frappe.db.get_value("Timesheet", log["timesheet_name"], "workflow_state"), approval.DRAFT
		)

	def test_send_for_approval_from_project_hub(self):
		self.send_and_reject()
		frappe.set_user(EMPLOYEE)
		draft = self.log_hours(frappe.utils.now(), frappe.utils.now())["timesheet_name"]

		result = send_timesheets_for_approval([self.timesheet, draft])

		self.assertEqual(sorted(result["sent"]), sorted([self.timesheet, draft]))
		self.assertEqual(result["failed"], [])
		for name in (self.timesheet, draft):
			self.assertEqual(frappe.db.get_value("Timesheet", name, "workflow_state"), approval.PENDING)

		# already waiting: reported back, nothing raised
		again = send_timesheets_for_approval([draft])
		self.assertEqual(again["sent"], [])
		self.assertEqual(again["failed"][0]["timesheet"], draft)

	def test_send_one_time_log_from_a_shared_timesheet(self):
		timesheet = frappe.get_doc("Timesheet", self.timesheet)
		timesheet.append(
			"time_logs",
			{
				"activity_type": "_Test Approval",
				"hours": 1,
				"from_time": "2026-10-05 10:00:00",
				"to_time": "2026-10-05 11:00:00",
				"task": self.task.name,
				"project": self.task.project,
			},
		)
		timesheet.save()
		second_log_name = timesheet.time_logs[-1].name

		frappe.set_user(EMPLOYEE)
		result = send_timelog_for_approval(self.log["timelog_name"])

		self.assertEqual(result["timelog"], self.log["timelog_name"])
		self.assertEqual(
			frappe.db.get_value("Timesheet", result["sent"][0], "workflow_state"),
			approval.PENDING,
		)
		self.assertEqual(
			frappe.db.get_value("Timesheet Detail", self.log["timelog_name"], "parent"),
			result["sent"][0],
		)
		self.assertEqual(
			frappe.db.get_value("Timesheet", self.timesheet, "workflow_state"),
			approval.DRAFT,
		)
		self.assertEqual(
			frappe.db.get_value("Timesheet Detail", second_log_name, "parent"),
			self.timesheet,
		)

	def test_split_passes_the_overlap_checks(self):
		"""Overlap checks are ERPNext's default: the moved row must not meet its own original."""
		for field in ("ignore_user_time_overlap", "ignore_employee_time_overlap"):
			previous = frappe.db.get_single_value("Projects Settings", field)
			self.addCleanup(frappe.db.set_single_value, "Projects Settings", field, previous)
			frappe.db.set_single_value("Projects Settings", field, 0)

		frappe.set_user(EMPLOYEE)
		first = self.log_hours("2027-03-01 08:00:00", "2027-03-01 10:00:00")
		timesheet = frappe.get_doc("Timesheet", first["timesheet_name"])
		timesheet.append(
			"time_logs",
			{
				"activity_type": "_Test Approval",
				"hours": 1,
				"from_time": "2027-03-01 10:00:00",
				"to_time": "2027-03-01 11:00:00",
				"task": self.task.name,
				"project": self.task.project,
			},
		)
		timesheet.save()
		second_log_name = timesheet.time_logs[-1].name

		result = send_timelog_for_approval(second_log_name)

		new_name = result["sent"][0]
		self.assertNotEqual(new_name, timesheet.name)
		self.assertEqual(result["timelog"], second_log_name)
		self.assertEqual(frappe.db.get_value("Timesheet Detail", second_log_name, "parent"), new_name)
		self.assertEqual(
			frappe.db.get_all("Timesheet Detail", {"parent": timesheet.name}, pluck="name"),
			[first["timelog_name"]],
		)

	# Approval queue
	# --------------

	def second_project_timesheet(self):
		"""Another waiting timesheet of the employee, on a second project of the same manager."""
		frappe.set_user("Administrator")
		project = frappe.new_doc("Project")
		project.project_name = f"_Test Approval {frappe.generate_hash(length=6)}"
		project.company = frappe.db.get_value("Company", {}, "name")
		project.project_manager = APPROVER
		project.insert()
		task = frappe.get_doc(
			{"doctype": "Task", "subject": "_Test Second", "project": project.name}
		).insert()
		frappe.set_user(EMPLOYEE)
		name = create_timelog(
			task=task.name,
			hours=1,
			activity_type="_Test Approval",
			description="Second",
			from_time="2026-10-12 08:00:00",
			to_time="2026-10-12 09:00:00",
		)["timesheet_name"]
		act(EMPLOYEE, name, approval.SEND_FOR_APPROVAL)
		return project.name, name

	def test_queue_filters_keep_every_option(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		other_project, other = self.second_project_timesheet()
		frappe.set_user(APPROVER)

		queue = get_timesheets_to_approve(project=self.task.project)

		self.assertEqual([item["name"] for item in queue["items"]], [self.timesheet])
		self.assertEqual(queue["total"], 1)
		self.assertTrue(
			{self.task.project, other_project} <= {option["name"] for option in queue["projects"]}
		)
		by_search = get_timesheets_to_approve(search="_test second")
		self.assertEqual([item["name"] for item in by_search["items"]], [other])
		by_date = get_timesheets_to_approve(start_date="2026-10-10", end_date="2026-10-13")
		self.assertEqual([item["name"] for item in by_date["items"]], [other])

	def test_queue_counts_everything_beyond_the_page(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		self.second_project_timesheet()
		frappe.set_user(APPROVER)

		queue = get_timesheets_to_approve(limit=1)

		self.assertEqual(len(queue["items"]), 1)
		self.assertEqual(queue["total"], 2)
		self.assertEqual(queue["total_hours"], 3)
		self.assertTrue(queue["has_more"])

	def test_queue_is_not_emptied_by_newer_hours_of_others(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		# newer, and not the approver's to decide: their own
		self.log_own_hours(APPROVER)
		frappe.set_user(APPROVER)

		queue = get_timesheets_to_approve(limit=1)

		self.assertEqual([item["name"] for item in queue["items"]], [self.timesheet])
		self.assertFalse(queue["has_more"])

	# Desk
	# ----

	def desk_actions(self, user, name=None):
		frappe.set_user(user)
		doc = frappe.get_doc("Timesheet", name or self.timesheet)
		method = frappe.get_hooks("override_whitelisted_methods")["frappe.model.workflow.get_transitions"][-1]
		actions = {transition["action"] for transition in frappe.get_attr(method)(doc.as_json())}
		doc.run_method("onload")
		return actions, doc.get_onload("may_decide_on_hours")

	def test_desk_offers_a_decision_only_to_those_who_may_take_it(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		decisions = {approval.APPROVE, approval.REJECT}

		for user in (APPROVER, MANAGER, SYSADMIN):
			actions, may_decide = self.desk_actions(user)
			self.assertTrue(decisions <= actions, user)
			self.assertTrue(may_decide, user)

		actions, may_decide = self.desk_actions(PROJECT_MANAGER)
		self.assertFalse(decisions & actions)
		self.assertFalse(may_decide)

		actions, may_decide = self.desk_actions(EMPLOYEE)
		self.assertEqual(actions, {approval.WITHDRAW})
		self.assertFalse(may_decide)

	def test_desk_offers_no_decision_on_own_hours(self):
		own = self.log_own_hours(MANAGER)

		actions, may_decide = self.desk_actions(MANAGER, own)

		self.assertFalse({approval.APPROVE, approval.REJECT} & actions)
		self.assertIn(approval.WITHDRAW, actions)
		self.assertFalse(may_decide)

	@patch(HAS_EMAIL_ACCOUNT, return_value=True)
	def test_a_db_set_during_submit_does_not_notify_twice(self, _has_email_account):
		set_notifications(email_on_approved=1)
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		controller = type(frappe.get_doc("Timesheet", self.timesheet))
		on_submit = controller.on_submit

		def on_submit_with_db_set(doc):
			on_submit(doc)
			# what another app's on_submit may do; db_set runs on_change again
			doc.db_set("note", "Reviewed", update_modified=False)

		with patch.object(controller, "on_submit", on_submit_with_db_set), patch(SENDMAIL) as sendmail:
			act(APPROVER, self.timesheet, approval.APPROVE)

		self.assertEqual(recipients_of(sendmail), [EMPLOYEE])

	def test_cannot_send_someone_elses_timesheet(self):
		frappe.set_user(APPROVER)
		result = send_timesheets_for_approval([self.timesheet])
		self.assertEqual(result["sent"], [])
		self.assertEqual(self.state().workflow_state, approval.DRAFT)

	def test_my_time_status_filters(self):
		self.send_and_reject()
		frappe.set_user(EMPLOYEE)
		pending = self.log_hours(frappe.utils.now(), frappe.utils.now())["timesheet_name"]
		act(EMPLOYEE, pending, approval.SEND_FOR_APPROVAL)
		frappe.set_user(EMPLOYEE)

		def timesheets(status):
			return {log.timesheet_name for log in get_my_timelogs(status=status)["timelogs"]}

		self.assertIn(self.timesheet, timesheets("To Send"))
		self.assertIn(self.timesheet, timesheets("Rejected"))
		self.assertNotIn(pending, timesheets("To Send"))
		self.assertEqual(timesheets("Pending Approval"), {pending})
		rejected_log = get_my_timelogs(status="Rejected")["timelogs"][0]
		self.assertEqual(rejected_log.rejection_reason, "Wrong project")
		self.assertEqual(rejected_log.reviewed_by_name, "Approver")

	@patch(HAS_EMAIL_ACCOUNT, return_value=True)
	def test_notifications(self, _has_email_account):
		set_notifications(email_on_pending=1, email_on_approved=1)
		with patch(SENDMAIL) as sendmail:
			act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		# the project manager is asked, not the employee who sent it
		self.assertEqual(recipients_of(sendmail), [APPROVER])

		with patch(SENDMAIL) as sendmail:
			frappe.set_user(APPROVER)
			approval.reject_timesheet(self.timesheet, "Missing description")
		self.assertEqual(recipients_of(sendmail), [EMPLOYEE])
		self.assertIn("Missing description", sendmail.call_args.kwargs["message"])
		self.assertTrue(
			frappe.db.exists(
				"Notification Log",
				{"for_user": EMPLOYEE, "document_type": "Timesheet", "document_name": self.timesheet},
			)
		)

		with patch(SENDMAIL) as sendmail:
			act(EMPLOYEE, self.timesheet, approval.RESUBMIT)
			act(APPROVER, self.timesheet, approval.APPROVE)
		self.assertEqual(recipients_of(sendmail), [APPROVER, EMPLOYEE])

	@patch(HAS_EMAIL_ACCOUNT, return_value=True)
	def test_by_default_only_a_rejection_notifies(self, _has_email_account):
		def bell(user):
			return frappe.db.exists(
				"Notification Log",
				{"for_user": user, "document_type": "Timesheet", "document_name": self.timesheet},
			)

		with patch(SENDMAIL) as sendmail:
			act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		sendmail.assert_not_called()
		self.assertFalse(bell(APPROVER))

		with patch(SENDMAIL) as sendmail:
			frappe.set_user(APPROVER)
			approval.reject_timesheet(self.timesheet, "Missing description")
		self.assertEqual(recipients_of(sendmail), [EMPLOYEE])
		self.assertTrue(bell(EMPLOYEE))

		frappe.db.delete("Notification Log", {"document_name": self.timesheet})
		with patch(SENDMAIL) as sendmail:
			act(EMPLOYEE, self.timesheet, approval.RESUBMIT)
			act(APPROVER, self.timesheet, approval.APPROVE)
		sendmail.assert_not_called()
		self.assertFalse(bell(APPROVER))
		self.assertFalse(bell(EMPLOYEE))

	@patch(HAS_EMAIL_ACCOUNT, return_value=True)
	def test_a_rejection_can_be_silenced_in_the_settings(self, _has_email_account):
		set_notifications(email_on_rejected=0, bell_on_rejected=0)
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		with patch(SENDMAIL) as sendmail:
			frappe.set_user(APPROVER)
			approval.reject_timesheet(self.timesheet, "Missing description")

		sendmail.assert_not_called()
		self.assertFalse(
			frappe.db.exists(
				"Notification Log",
				{"for_user": EMPLOYEE, "document_type": "Timesheet", "document_name": self.timesheet},
			)
		)

	@patch(HAS_EMAIL_ACCOUNT, return_value=False)
	def test_without_email_account_the_bell_still_rings(self, _has_email_account):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		frappe.clear_messages()
		with patch(SENDMAIL, side_effect=AssertionError("no e-mail without an account")) as sendmail:
			approval.reject_timesheet(self.timesheet, "Missing description")

		sendmail.assert_not_called()
		self.assertEqual(frappe.get_message_log(), [])
		self.assertTrue(
			frappe.db.exists(
				"Notification Log",
				{"for_user": EMPLOYEE, "document_type": "Timesheet", "document_name": self.timesheet},
			)
		)

	def test_failing_notification_does_not_block_or_show_errors(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		frappe.clear_messages()

		def broken(*args, **kwargs):
			frappe.throw(_("Mail server down"))

		set_notifications(email_on_approved=1)
		with patch(HAS_EMAIL_ACCOUNT, return_value=True), patch(SENDMAIL, side_effect=broken):
			apply_workflow(frappe.get_doc("Timesheet", self.timesheet), approval.APPROVE)

		self.assertEqual(self.state().workflow_state, approval.APPROVED)
		self.assertEqual(frappe.get_message_log(), [])

	def test_approvers_fall_back_to_timesheet_managers(self):
		doc = frappe.get_doc("Timesheet", self.timesheet)
		for row in doc.time_logs:
			row.project = None
		doc.parent_project = None
		self.assertIn(MANAGER, approval.get_approvers(doc))
		self.assertNotIn(EMPLOYEE, approval.get_approvers(doc))

	def test_backfill_of_existing_timesheets(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		act(APPROVER, self.timesheet, approval.APPROVE)
		frappe.set_user(EMPLOYEE)
		draft = self.log_hours(frappe.utils.now(), frappe.utils.now())["timesheet_name"]
		for name in (self.timesheet, draft):
			frappe.db.set_value("Timesheet", name, "workflow_state", None, update_modified=False)

		approval.backfill_workflow_state()

		self.assertEqual(self.state().workflow_state, approval.APPROVED)
		self.assertEqual(frappe.db.get_value("Timesheet", draft, "workflow_state"), approval.DRAFT)

	# Withdraw
	# --------

	def test_author_withdraws_before_review_and_can_correct(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		act(EMPLOYEE, self.timesheet, approval.WITHDRAW)

		doc = frappe.get_doc("Timesheet", self.timesheet)
		self.assertEqual((doc.workflow_state, doc.docstatus), (approval.DRAFT, 0))
		self.assertFalse(doc.approval_requested_on)
		frappe.set_user(EMPLOYEE)
		update_timelog(self.log["timelog_name"], hours=1, to_time="2026-10-05 09:00:00")
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		self.assertEqual(self.state().workflow_state, approval.PENDING)

	def test_only_the_author_can_withdraw(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		for user in (APPROVER, SYSADMIN):
			with self.assertRaises(WorkflowTransitionError, msg=user):
				act(user, self.timesheet, approval.WITHDRAW)
		self.assertEqual(self.state().workflow_state, approval.PENDING)

	def test_withdraw_from_project_hub(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(EMPLOYEE)

		result = withdraw_timesheets_from_approval([self.timesheet])

		self.assertEqual(result, {"withdrawn": [self.timesheet], "failed": []})
		self.assertEqual(self.state().workflow_state, approval.DRAFT)
		# a draft cannot be withdrawn again
		again = withdraw_timesheets_from_approval([self.timesheet])
		self.assertEqual(again["withdrawn"], [])
		self.assertEqual(again["failed"][0]["timesheet"], self.timesheet)

	def test_reviewed_timesheet_cannot_be_withdrawn(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		act(APPROVER, self.timesheet, approval.APPROVE)
		with self.assertRaises(WorkflowTransitionError):
			act(EMPLOYEE, self.timesheet, approval.WITHDRAW)

	# No self-approval
	# ----------------

	def log_own_hours(self, user):
		frappe.set_user(user)
		name = self.log_hours("2026-10-06 08:00:00", "2026-10-06 10:00:00")["timesheet_name"]
		act(user, name, approval.SEND_FOR_APPROVAL)
		return name

	def test_approver_cannot_approve_or_reject_own_hours(self):
		own = self.log_own_hours(APPROVER)

		frappe.set_user(APPROVER)
		with self.assertRaises(frappe.ValidationError):
			apply_workflow(frappe.get_doc("Timesheet", own), approval.APPROVE)
		with self.assertRaises(frappe.PermissionError):
			approval.reject_timesheet(own, "Not mine to judge")
		self.assertEqual(frappe.db.get_value("Timesheet", own, "workflow_state"), approval.PENDING)

		# another approver reviews them
		act(MANAGER, own, approval.APPROVE)
		self.assertEqual(frappe.db.get_value("Timesheet", own, "workflow_state"), approval.APPROVED)

	def test_hours_entered_for_the_approver_by_someone_else_are_still_theirs(self):
		frappe.set_user("Administrator")
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Approver",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
				"company": frappe.db.get_value("Company", {}, "name"),
				"user_id": APPROVER,
			}
		).insert()
		doc = frappe.get_doc(
			{
				"doctype": "Timesheet",
				"employee": employee.name,
				"time_logs": [
					{
						"activity_type": "_Test Approval",
						"hours": 1,
						"from_time": "2026-10-07 08:00:00",
						"to_time": "2026-10-07 09:00:00",
					}
				],
			}
		).insert()
		apply_workflow(doc, approval.SEND_FOR_APPROVAL)

		with self.assertRaises(frappe.PermissionError):
			act(APPROVER, doc.name, approval.APPROVE)

	def test_approver_cannot_edit_own_pending_hours(self):
		own = self.log_own_hours(APPROVER)
		frappe.set_user(APPROVER)
		doc = frappe.get_doc("Timesheet", own)
		doc.time_logs[0].description = "Changed after sending"
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def pending_hours_as(self, user):
		frappe.set_user(user)
		return frappe.get_doc("Timesheet", self.timesheet)

	def move_to_a_project_of(self, user, doc):
		"""Point every row of the loaded timesheet at a new project managed by the user."""
		session_user = frappe.session.user
		frappe.set_user("Administrator")
		project = frappe.new_doc("Project")
		project.project_name = f"_Test Approval {frappe.generate_hash(length=6)}"
		project.company = frappe.db.get_value("Company", {}, "name")
		project.project_manager = user
		project.insert()
		task = frappe.get_doc({"doctype": "Task", "subject": "_Test Moved", "project": project.name}).insert()
		frappe.set_user(session_user)

		doc.parent_project = project.name
		for row in doc.time_logs:
			row.project, row.task = project.name, task.name

	def test_a_manager_who_is_not_an_approver_cannot_edit_pending_hours(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		doc = self.pending_hours_as(PROJECT_MANAGER)
		doc.time_logs[0].description = "Changed by someone else"

		with self.assertRaises(frappe.ValidationError):
			doc.save()
		self.assertEqual(
			frappe.db.get_value("Timesheet Detail", doc.time_logs[0].name, "description"), "Work"
		)

	def test_moving_pending_hours_to_own_project_gives_no_rights(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		# in one save, so the check has to look at the hours as they were sent
		doc = self.pending_hours_as(PROJECT_MANAGER)
		self.move_to_a_project_of(PROJECT_MANAGER, doc)
		with self.assertRaises(frappe.ValidationError):
			doc.save()

		# nor does it let them approve in the same step
		doc = self.pending_hours_as(PROJECT_MANAGER)
		self.move_to_a_project_of(PROJECT_MANAGER, doc)
		doc.workflow_state = approval.APPROVED
		with self.assertRaises(frappe.PermissionError):
			doc.submit()
		self.assertEqual(self.state().workflow_state, approval.PENDING)

	def test_approvers_still_correct_pending_hours(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		for user in (APPROVER, MANAGER, SYSADMIN):
			doc = self.pending_hours_as(user)
			doc.time_logs[0].description = f"Corrected by {user}"
			doc.save()

			self.assertEqual(
				frappe.db.get_value("Timesheet Detail", doc.time_logs[0].name, "description"),
				f"Corrected by {user}",
			)

	# For other apps (e.g. a time settlement page)
	# --------------------------------------------

	def test_approve_timesheet_submits_it(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)

		approval.approve_timesheet(self.timesheet)

		state = self.state()
		self.assertEqual(
			(state.workflow_state, state.docstatus, state.status), (approval.APPROVED, 1, "Submitted")
		)

	def test_approve_timesheet_stores_billable_decision(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		row = frappe.get_doc("Timesheet", self.timesheet).time_logs[0].name

		approval.approve_timesheet(self.timesheet, {row: 0})

		self.assertEqual(frappe.db.get_value("Timesheet Detail", row, "is_billable"), 0)
		self.assertEqual(self.state().docstatus, 1)

	def test_rejected_view_lists_rejected_timesheets_with_reason(self):
		self.send_and_reject()
		frappe.set_user(APPROVER)

		pending = get_timesheets_to_approve(project=self.task.project)
		rejected = get_timesheets_to_approve(project=self.task.project, state="rejected")

		self.assertEqual(pending["items"], [])
		self.assertEqual([item["name"] for item in rejected["items"]], [self.timesheet])
		self.assertTrue(rejected["items"][0]["rejection_reason"])
		self.assertEqual((rejected["counts"]["rejected"], pending["counts"]["rejected"]), (1, 1))

	def test_set_billable_saves_without_approving(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		row = frappe.get_doc("Timesheet", self.timesheet).time_logs[0].name

		approval.set_billable(self.timesheet, {row: 0})
		self.assertEqual(frappe.db.get_value("Timesheet Detail", row, "is_billable"), 0)
		approval.set_billable(self.timesheet, {row: 1})

		self.assertEqual(frappe.db.get_value("Timesheet Detail", row, "is_billable"), 1)
		state = self.state()
		self.assertEqual((state.workflow_state, state.docstatus), (approval.PENDING, 0))

	def test_set_billable_refuses_who_may_not_decide(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		row = frappe.get_doc("Timesheet", self.timesheet).time_logs[0].name
		frappe.set_user(EMPLOYEE)
		with self.assertRaises(frappe.PermissionError):
			approval.set_billable(self.timesheet, {row: 0})

	def test_approve_timesheet_refuses_bad_billable_entries(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		row = frappe.get_doc("Timesheet", self.timesheet).time_logs[0].name

		with self.assertRaises(frappe.ValidationError):
			approval.approve_timesheet(self.timesheet, {"not-a-row": 1})
		for bad in ("abc", None, 5, 0.5):
			with self.assertRaises(frappe.ValidationError):
				approval.approve_timesheet(self.timesheet, {row: bad})
		self.assertEqual(self.state().docstatus, 0)

	def test_approve_timesheet_refuses_hours_that_were_not_sent(self):
		frappe.set_user(APPROVER)
		with self.assertRaises(frappe.ValidationError):
			approval.approve_timesheet(self.timesheet)

		self.send_and_reject()
		with self.assertRaises(frappe.ValidationError):
			approval.approve_timesheet(self.timesheet)
		self.assertEqual(self.state().docstatus, 0)

	def test_approve_timesheet_refuses_who_may_not_decide(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		for user in (EMPLOYEE, PROJECT_MANAGER):
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError):
				approval.approve_timesheet(self.timesheet)

	def draft_for_the_employee(self, from_time, to_time):
		frappe.set_user(EMPLOYEE)
		return self.log_hours(from_time, to_time)["timesheet_name"]

	def test_hours_moved_out_of_a_waiting_timesheet_stay_sent(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		moved = self.draft_for_the_employee("2026-10-20 08:00:00", "2026-10-20 10:00:00")
		frappe.set_user(APPROVER)
		source = frappe.get_doc("Timesheet", self.timesheet)

		approval.keep_as_sent(moved, source)

		state, sent_on = frappe.db.get_value("Timesheet", moved, ["workflow_state", "approval_requested_on"])
		self.assertEqual((state, sent_on), (approval.PENDING, source.approval_requested_on))

	def test_the_approver_who_split_the_hours_can_still_decide_on_them(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(APPROVER)
		source = frappe.get_doc("Timesheet", self.timesheet)
		# created by the approver, as when splitting
		moved = self.log_hours("2026-10-21 08:00:00", "2026-10-21 10:00:00")["timesheet_name"]

		approval.keep_as_sent(moved, source)
		approval.approve_timesheet(moved)

		self.assertEqual(frappe.db.get_value("Timesheet", moved, "docstatus"), 1)

	def test_only_sent_hours_are_kept_as_sent(self):
		moved = self.draft_for_the_employee("2026-10-20 08:00:00", "2026-10-20 10:00:00")
		frappe.set_user(APPROVER)

		# the source was never sent
		with self.assertRaises(frappe.PermissionError):
			approval.keep_as_sent(moved, frappe.get_doc("Timesheet", self.timesheet))

		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		frappe.set_user(PROJECT_MANAGER)
		# not an approver of the source
		with self.assertRaises(frappe.PermissionError):
			approval.keep_as_sent(moved, frappe.get_doc("Timesheet", self.timesheet))
		self.assertEqual(frappe.db.get_value("Timesheet", moved, "workflow_state"), approval.DRAFT)

	def test_timesheet_user_role_can_send_hours(self):
		# the self-service role of apps that manage time, e.g. Project Control
		frappe.set_user("Administrator")
		if not frappe.db.exists("Role", "Timesheet User"):
			frappe.get_doc({"doctype": "Role", "role_name": "Timesheet User", "desk_access": 1}).insert()
		approval.setup()

		workflow = frappe.get_doc("Workflow", approval.WORKFLOW_NAME)
		sends = {row.allowed for row in workflow.transitions if row.action == approval.SEND_FOR_APPROVAL}
		self.assertIn("Timesheet User", sends)

	def test_only_the_assigned_project_manager_approves(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)
		with self.assertRaises(frappe.PermissionError):
			act(PROJECT_MANAGER, self.timesheet, approval.APPROVE)
		self.assertEqual(self.state().workflow_state, approval.PENDING)

		frappe.set_user("Administrator")
		frappe.db.set_value("Project", self.task.project, "project_manager", PROJECT_MANAGER)
		act(PROJECT_MANAGER, self.timesheet, approval.APPROVE)
		self.assertEqual(self.state().workflow_state, approval.APPROVED)

	# Timesheet Manager: everybody else's hours
	# -----------------------------------------

	def test_timesheet_manager_approves_a_project_with_its_own_manager(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		frappe.set_user(MANAGER)
		queue = get_timesheets_to_approve(project=self.task.project)
		self.assertIn(self.timesheet, [item["name"] for item in queue["items"]])
		approve_timesheet_for_project_manager(self.timesheet)

		self.assertEqual(self.state().workflow_state, approval.APPROVED)
		self.assertEqual(frappe.db.get_value("Timesheet", self.timesheet, "reviewed_by"), MANAGER)

	def test_timesheet_manager_rejects_a_project_with_its_own_manager(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		frappe.set_user(MANAGER)
		approval.reject_timesheet(self.timesheet, "Wrong task")

		self.assertEqual(self.state().workflow_state, approval.REJECTED)

	def test_timesheet_manager_does_not_decide_on_own_hours(self):
		own = self.log_own_hours(MANAGER)

		frappe.set_user(MANAGER)
		queue = get_timesheets_to_approve(project=self.task.project)
		self.assertNotIn(own, [item["name"] for item in queue["items"]])
		with self.assertRaises(frappe.PermissionError):
			approve_timesheet_for_project_manager(own)
		self.assertEqual(frappe.db.get_value("Timesheet", own, "workflow_state"), approval.PENDING)

	# System Manager: full rights
	# ---------------------------

	def test_system_manager_sees_approves_and_cancels(self):
		act(EMPLOYEE, self.timesheet, approval.SEND_FOR_APPROVAL)

		frappe.set_user(SYSADMIN)
		self.assertIn(self.timesheet, frappe.get_list("Timesheet", pluck="name"))
		act(SYSADMIN, self.timesheet, approval.APPROVE)
		act(SYSADMIN, self.timesheet, approval.CANCEL)
		self.assertEqual(self.state().workflow_state, approval.CANCELLED)

	def test_system_manager_approves_own_hours(self):
		own = self.log_own_hours(SYSADMIN)
		act(SYSADMIN, own, approval.APPROVE)
		self.assertEqual(frappe.db.get_value("Timesheet", own, "workflow_state"), approval.APPROVED)

	def test_submit_permission_comes_from_the_workflow(self):
		def can_submit(role):
			return frappe.db.get_value(
				"Custom DocPerm", {"parent": "Timesheet", "role": role, "permlevel": 0}, "submit"
			)

		for role in ("Projects User", "HR User"):
			self.assertFalse(can_submit(role), role)
		for role in (
			"Projects Manager",
			approval.PROJECT_MANAGER,
			approval.TIMESHEET_MANAGER,
			"System Manager",
		):
			self.assertTrue(can_submit(role), role)
