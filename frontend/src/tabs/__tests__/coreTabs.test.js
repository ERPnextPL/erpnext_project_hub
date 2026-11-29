import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import tabRegistry, { getNavItems } from "../../tabRegistry";
import { registerCoreTabs } from "../coreTabs";

// The web page sets frappe.user_roles (www/project-hub.html); desk's
// frappe.user.has_role does not exist there.
function signInAs(roles) {
	vi.stubGlobal("window", { frappe: { user: {}, user_roles: roles } });
}

function showsApprovalTab() {
	return getNavItems().some((item) => item.key === "timesheet-approval");
}

describe("Time Approval tab", () => {
	beforeEach(() => {
		tabRegistry.reset();
		registerCoreTabs();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it.each(["Project Manager", "Projects Manager", "Timesheet Manager", "System Manager"])(
		"is shown to the %s role",
		(role) => {
			signInAs(["Projekt HUB User", role]);
			expect(showsApprovalTab()).toBe(true);
		}
	);

	it("is hidden from an employee who reviews nobody's hours", () => {
		signInAs(["Projekt HUB User", "Projects User", "Employee"]);
		expect(showsApprovalTab()).toBe(false);
	});

	it("is hidden while the roles are unknown", () => {
		vi.stubGlobal("window", {});
		expect(showsApprovalTab()).toBe(false);
	});

	it("sends a hidden tab's address back to the project list", () => {
		signInAs(["Employee"]);
		const route = tabRegistry.getRoutes().find((item) => item.name === "TimesheetApproval");
		expect(route.beforeEnter()).toEqual({ path: "/project-hub" });
	});
});
