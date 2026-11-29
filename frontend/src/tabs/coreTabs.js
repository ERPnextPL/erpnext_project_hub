/**
 * Core tabs registration
 * These are the default tabs available in the base version
 */
import { registerTab } from '../tabRegistry';
import { Folder, CheckSquare, Timer, CalendarRange, ClipboardCheck } from 'lucide-vue-next';

// Roles that decide on other people's hours (REVIEWER_ROLES in timesheet_approval.py).
const TIMESHEET_REVIEWER_ROLES = [
	'Project Manager',
	'Projects Manager',
	'Timesheet Manager',
	'System Manager',
];

/**
 * Register all core tabs
 */
export function registerCoreTabs() {
	// Projects tab
	registerTab({
		key: 'projects',
		routeName: 'ProjectList',
		path: '/project-hub',
		labelKey: 'Projects',
		icon: Folder,
		color: 'text-blue-600',
		bg: 'bg-blue-50',
		component: () => import('../pages/ProjectList.vue'),
		order: 10,
	});

	// My Tasks tab
	registerTab({
		key: 'tasks',
		routeName: 'MyTasks',
		path: '/project-hub/my-tasks',
		labelKey: 'Tasks',
		icon: CheckSquare,
		color: 'text-blue-500',
		bg: 'bg-blue-50',
		component: () => import('../pages/MyTasks.vue'),
		order: 20,
	});

	// My Time Logs tab
	registerTab({
		key: 'my-time',
		routeName: 'MyTimeLogs',
		path: '/project-hub/my-time-logs',
		labelKey: 'My Time',
		icon: Timer,
		color: 'text-amber-600',
		bg: 'bg-amber-50',
		component: () => import('../pages/MyTimeLogs.vue'),
		order: 30,
	});

	// Work planning tab: weekly plan of employees' hours on projects
	registerTab({
		key: 'work-planning',
		routeName: 'WorkPlanning',
		path: '/project-hub/work-planning',
		labelKey: 'Work Planning',
		icon: CalendarRange,
		color: 'text-violet-600',
		bg: 'bg-violet-50',
		component: () => import('../pages/WorkPlanning.vue'),
		order: 35,
	});

	// Timesheet approval queue for project managers and authorized reviewers.
	registerTab({
		key: 'timesheet-approval',
		routeName: 'TimesheetApproval',
		path: '/project-hub/timesheet-approval',
		labelKey: 'Time Approval',
		icon: ClipboardCheck,
		color: 'text-orange-600',
		bg: 'bg-orange-50',
		component: () => import('../pages/TimesheetApproval.vue'),
		order: 40,
		// frappe.user_roles is set by www/project-hub.html; the page has no frappe.user.has_role.
		isVisible: () =>
			TIMESHEET_REVIEWER_ROLES.some((role) => window.frappe?.user_roles?.includes(role)),
	});
}
