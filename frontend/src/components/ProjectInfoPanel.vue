<script setup>
import { ref, computed, watch } from "vue";
import { useTaskStore } from "../stores/taskStore";
import { toOpenableUrl } from "../utils/url";
import DatePickerField from "./DatePickerField.vue";
import {
	Calendar,
	Clock,
	User,
	FileText,
	Link,
	ExternalLink,
	TrendingUp,
	AlertCircle,
	ChevronDown,
	ChevronUp,
	Contact2,
} from "lucide-vue-next";

const props = defineProps({
	project: {
		type: Object,
		required: true,
	},
});

const realWindow = typeof globalThis !== "undefined" ? globalThis.window : undefined;
const translate = (text) => {
	return typeof realWindow !== "undefined" && typeof realWindow.__ === "function"
		? realWindow.__(text)
		: text;
};

const formatDate = (dateStr) => {
	if (!dateStr) return translate("Not set");
	const date = new Date(dateStr);
	return date.toLocaleDateString("en-US", {
		day: "2-digit",
		month: "2-digit",
		year: "numeric",
	});
};

const formatHours = (hours) => {
	if (!hours || hours === 0) return "0h";
	return `${hours.toFixed(1)}h`;
};

const hoursProgress = computed(() => {
	if (!props.project.estimated_hours || props.project.estimated_hours === 0) return 0;
	return Math.min(
		100,
		Math.round((props.project.total_hours / props.project.estimated_hours) * 100)
	);
});

const isOverBudget = computed(() => {
	return (
		props.project.estimated_hours > 0 &&
		props.project.total_hours > props.project.estimated_hours
	);
});

const isOverdue = computed(() => {
	if (!props.project.expected_end_date) return false;
	const endDate = new Date(props.project.expected_end_date);
	const today = new Date();
	return endDate < today && props.project.status !== "Completed";
});

const isExpanded = ref(false);

const documentationLinkUrl = computed(() => toOpenableUrl(editableDocumentationUrl.value));
const canEdit = computed(() => !!props.project?.is_manager);

const store = useTaskStore();
const isSaving = ref(false);

const editableExpectedStart = ref("");
const editableExpectedEnd = ref("");
const editableDocumentationUrl = ref("");
const editableNotes = ref("");

watch(
	() => props.project,
	(p) => {
		editableExpectedStart.value = p?.expected_start_date || "";
		editableExpectedEnd.value = p?.expected_end_date || "";
		editableDocumentationUrl.value = p?.documentation_url || "";
		editableNotes.value = p?.notes || "";
	},
	{ immediate: true }
);

const toggleExpand = () => {
	isExpanded.value = !isExpanded.value;
};

function openProjectInDesk() {
	realWindow?.open(`/app/project/${encodeURIComponent(props.project.name)}`, "_blank", "noopener,noreferrer");
}

async function saveDateField(field, value) {
	await saveProjectField(
		field,
		value,
		translate("Project dates saved"),
		translate("Could not save project dates"),
		() => {
			editableExpectedStart.value = props.project.expected_start_date || "";
			editableExpectedEnd.value = props.project.expected_end_date || "";
		}
	);
}

async function saveProjectField(field, value, successMessage, errorMessage, onError) {
	isSaving.value = true;
	try {
		await store.updateProject(props.project.name, { [field]: value });
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: successMessage,
				indicator: "green",
			});
		}
	} catch (e) {
		onError?.();
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: errorMessage,
				indicator: "red",
			});
		}
	} finally {
		isSaving.value = false;
	}
}

async function saveDocumentationUrl() {
	await saveProjectField(
		"documentation_url",
		editableDocumentationUrl.value,
		translate("Documentation link saved"),
		translate("Could not save documentation link"),
		() => {
			editableDocumentationUrl.value = props.project.documentation_url || "";
		}
	);
}

async function saveNotes() {
	await saveProjectField(
		"notes",
		editableNotes.value,
		translate("Project notes saved"),
		translate("Could not save project notes"),
		() => {
			editableNotes.value = props.project.notes || "";
		}
	);
}
</script>

<template>
	<div class="bg-white border-b border-gray-200">
		<div
			class="px-4 sm:px-6 py-3 flex items-center justify-between cursor-pointer hover:bg-gray-50"
			@click="toggleExpand"
		>
			<div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
				<h3 class="text-sm font-semibold text-gray-700">
					{{ translate("Project Information") }}
				</h3>
				<button
					type="button"
					class="inline-flex items-center gap-1 px-2 py-1 text-xs font-medium rounded-md border border-gray-200 text-gray-600 bg-white hover:bg-gray-100 transition-colors"
					@click.stop="openProjectInDesk"
				>
					<ExternalLink class="w-3.5 h-3.5" />
					{{ translate("Open in Desk") }}
				</button>
				<div
					class="flex min-w-0 items-center gap-1.5 text-sm sm:ml-3"
					:title="project.project_manager || null"
				>
					<User class="w-4 h-4 text-gray-600 flex-shrink-0" />
					<span class="flex-shrink-0 text-gray-700">{{ translate("Project Manager") }}:</span>
					<span
						class="truncate font-medium"
						:class="project.project_manager_name ? 'text-gray-900' : 'text-gray-600'"
					>
						{{ project.project_manager_name || translate("Not assigned") }}
					</span>
				</div>
			</div>
			<button
				type="button"
				class="hub-tap p-1 rounded hover:bg-gray-200 transition-colors"
				@click.stop="toggleExpand"
			>
				<ChevronUp v-if="isExpanded" class="w-4 h-4 text-gray-500" />
				<ChevronDown v-else class="w-4 h-4 text-gray-500" />
			</button>
		</div>

		<Transition name="expand">
			<div v-if="isExpanded" class="px-4 sm:px-6 pb-4">
				<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
					<!-- Dates Section -->
					<div class="space-y-2">
						<div class="flex items-start gap-2">
							<Calendar class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">
									{{ translate("Planned Start") }}
								</div>
								<DatePickerField
									id="project-expected-start"
									v-model="editableExpectedStart"
									:disabled="isSaving || !canEdit"
									@update:model-value="saveDateField('expected_start_date', $event)"
								/>
								<div class="text-xs text-gray-400 mt-0.5">
									{{ formatDate(project.expected_start_date) }}
								</div>
							</div>
						</div>
						<div class="flex items-start gap-2">
							<Calendar class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">
									{{ translate("Planned End") }}
								</div>
								<div
									class="text-sm font-medium"
									:class="isOverdue ? 'text-red-600' : 'text-gray-900'"
								>
									<DatePickerField
										id="project-expected-end"
										v-model="editableExpectedEnd"
										:disabled="isSaving || !canEdit"
										@update:model-value="saveDateField('expected_end_date', $event)"
									/>
									<div class="text-xs text-gray-400 mt-0.5">
										{{ formatDate(project.expected_end_date) }}
										<span v-if="isOverdue" class="ml-1 text-xs">{{
											translate("(Overdue)")
										}}</span>
									</div>
								</div>
							</div>
						</div>
					</div>

					<!-- Actual Dates Section -->
					<div class="space-y-2">
						<div class="flex items-start gap-2">
							<Calendar class="w-4 h-4 text-blue-500 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">{{ translate("Actual Start") }}</div>
								<div class="text-sm font-medium text-gray-900">
									{{ formatDate(project.actual_start_date) }}
								</div>
							</div>
						</div>
						<div class="flex items-start gap-2">
							<Calendar class="w-4 h-4 text-blue-500 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">{{ translate("Actual End") }}</div>
								<div class="text-sm font-medium text-gray-900">
									{{ formatDate(project.actual_end_date) }}
								</div>
							</div>
						</div>
					</div>

					<!-- Hours Section -->
					<div class="space-y-2">
						<div class="flex items-start gap-2">
							<Clock class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">{{ translate("Estimated Hours") }}</div>
								<div class="text-sm font-medium text-gray-900">
									{{ formatHours(project.estimated_hours) }}
								</div>
							</div>
						</div>
						<div class="flex items-start gap-2">
							<TrendingUp
								class="w-4 h-4 mt-0.5 flex-shrink-0"
								:class="isOverBudget ? 'text-red-500' : 'text-green-500'"
							/>
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">{{ translate("Logged Hours") }}</div>
								<div
									class="text-sm font-medium"
									:class="isOverBudget ? 'text-red-600' : 'text-gray-900'"
								>
									{{ formatHours(project.total_hours) }}
									<span
										v-if="project.estimated_hours > 0"
										class="text-xs text-gray-500 ml-1"
									>
										({{ hoursProgress }}%)
									</span>
								</div>
							</div>
						</div>
						<!-- Hours progress bar -->
						<div v-if="project.estimated_hours > 0" class="mt-2">
							<div class="w-full h-1.5 bg-gray-100 rounded-full overflow-hidden">
								<div
									class="h-full rounded-full transition-all duration-300"
									:class="isOverBudget ? 'bg-red-500' : 'bg-green-500'"
									:style="{ width: Math.min(100, hoursProgress) + '%' }"
								></div>
							</div>
						</div>
					</div>

					<!-- Customer Section -->
					<div class="space-y-2">
						<div class="flex items-start gap-2">
							<img
								v-if="project.customer_image"
								:src="project.customer_image"
								:alt="project.customer_name"
								class="w-8 h-8 rounded-md object-contain border border-gray-100 bg-white flex-shrink-0 mt-0.5"
							/>
							<User v-else class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">{{ translate("Customer") }}</div>
								<a
									v-if="project.customer"
									:href="`/app/customer/${encodeURIComponent(project.customer)}`"
									target="_blank"
									rel="noopener noreferrer"
									class="text-sm font-medium text-blue-600 hover:underline truncate block"
									:title="project.customer_name || project.customer"
									@click.stop
								>
									{{ project.customer_name || project.customer }}
								</a>
								<div v-else class="text-sm font-medium text-gray-400">
									{{ translate("Not assigned") }}
								</div>
							</div>
						</div>
						<div
							v-if="project.customer_contact_name || project.customer_contact_email || project.customer_contact_phone"
							class="flex items-start gap-2"
						>
							<Contact2 class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">{{ translate("Client Contact") }}</div>
								<div
									v-if="project.customer_contact_name"
									class="text-sm font-medium text-gray-900 truncate"
								>
									{{ project.customer_contact_name }}
								</div>
								<a
									v-if="project.customer_contact_email"
									:href="`mailto:${project.customer_contact_email}`"
									class="text-xs text-blue-600 hover:underline block truncate"
									@click.stop
								>
									{{ project.customer_contact_email }}
								</a>
								<a
									v-if="project.customer_contact_phone"
									:href="`tel:${project.customer_contact_phone}`"
									class="text-xs text-gray-500 hover:underline block"
									@click.stop
								>
									{{ project.customer_contact_phone }}
								</a>
							</div>
						</div>
						<div class="flex items-start gap-2">
							<Link class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500">
									{{ translate("Documentation URL") }}
								</div>
								<div class="mt-1 flex items-center gap-2">
									<input
										v-model="editableDocumentationUrl"
										type="url"
										class="min-w-0 flex-1 text-sm border-gray-300 rounded-md focus:ring-blue-500 focus:border-blue-500 disabled:opacity-50 disabled:cursor-not-allowed"
										:placeholder="translate('https://docs.example.com')"
										@blur="saveDocumentationUrl"
										:disabled="isSaving || !canEdit"
									/>
									<a
										v-if="documentationLinkUrl"
										:href="documentationLinkUrl"
										target="_blank"
										rel="noopener noreferrer"
										:title="translate('Open link')"
										class="inline-flex shrink-0 items-center gap-1 rounded-md border border-gray-300 px-3 py-1.5 text-sm font-medium text-blue-600 hover:bg-blue-50"
									>
										{{ translate("Open link") }}
										<span aria-hidden="true">↗</span>
									</a>
								</div>
							</div>
						</div>
					</div>
				</div>

				<!-- Notes Section -->
				<div class="mt-4 pt-4 border-t border-gray-100">
					<div class="flex items-start gap-2">
						<FileText class="w-4 h-4 text-gray-400 mt-0.5 flex-shrink-0" />
							<div class="flex-1 min-w-0">
								<div class="text-xs text-gray-500 mb-1">{{ translate("Notes") }}</div>
							<textarea
								v-model="editableNotes"
								rows="4"
								class="mt-1 w-full text-sm border-gray-300 rounded-md focus:ring-blue-500 focus:border-blue-500 disabled:opacity-50 disabled:cursor-not-allowed"
								:placeholder="translate('Add project notes...')"
								@blur="saveNotes"
								:disabled="isSaving || !canEdit"
							></textarea>
							<div class="text-xs text-gray-400 mt-1">
								{{ translate("Leave empty to clear notes") }}
							</div>
						</div>
					</div>
				</div>

				<!-- Warnings -->
				<div v-if="isOverdue || isOverBudget" class="mt-4 pt-4 border-t border-gray-100">
						<div class="flex items-start gap-2 text-amber-600">
							<AlertCircle class="w-4 h-4 mt-0.5 flex-shrink-0" />
							<div class="text-sm">
								<span v-if="isOverdue">{{ translate("Project is overdue.") }} </span>
								<span v-if="isOverBudget">
									{{ translate("Hours budget exceeded by") }}
									{{ formatHours(project.total_hours - project.estimated_hours) }}.
								</span>
							</div>
						</div>
				</div>
			</div>
		</Transition>
	</div>
</template>

<style scoped>
.expand-enter-active,
.expand-leave-active {
	transition: all 0.3s ease;
	overflow: hidden;
}

.expand-enter-from,
.expand-leave-to {
	max-height: 0;
	opacity: 0;
}

.expand-enter-to,
.expand-leave-from {
	max-height: 500px;
	opacity: 1;
}
</style>
