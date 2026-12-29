<template>
	<PageHeader :breadcrumbs="breadcrumbs">
		<template #actions>
			<template v-if="sheet">
				<Button v-if="sheet.can_edit_details" @click="startEditing">
					{{ __('Edit') }}
				</Button>
				<Button
					v-if="sheet.can_delete && !dirty"
					theme="red"
					:loading="deleter.loading"
					@click="remove"
				>
					{{ __('Delete') }}
				</Button>
				<Button
					v-if="sheet.status === 'Published'"
					:route="{ name: 'MarkList', params: { examName } }"
				>
					{{ __('Mark list') }}
				</Button>
				<Button
					v-if="sheet.can_edit"
					variant="solid"
					:disabled="!dirty"
					:loading="saver.loading"
					@click="save"
				>
					{{ __('Save') }}
				</Button>
				<Button
					v-if="canSubmit"
					:disabled="dirty || sheet.missing > 0"
					:loading="submitter.loading"
					@click="handled(submitter.submit({ exam: examName }))"
				>
					{{ __('Submit') }}
				</Button>
				<template v-if="canDecide">
					<Button @click="returning = true">{{ __('Return') }}</Button>
					<Button
						variant="solid"
						:loading="approver.loading"
						@click="handled(approver.submit({ exam: examName }))"
					>
						{{ __('Approve') }}
					</Button>
				</template>
			</template>
		</template>
	</PageHeader>

	<div v-if="errorMessage" class="p-5 text-base text-ink-red-3">
		{{ errorMessage }}
	</div>

	<div v-else-if="sheet" class="p-5">
		<div class="mb-3 flex flex-wrap items-center gap-3">
			<h1 class="text-lg-semibold text-ink-gray-9">{{ sheet.title }}</h1>
			<Badge :theme="statusTheme[sheet.status]">{{ __(sheet.status) }}</Badge>
			<span v-if="sheet.missing" class="text-sm text-ink-gray-6">
				{{ __('Cells still to fill') }}: {{ sheet.missing }}
			</span>
		</div>

		<p v-if="sheet.return_note" class="mb-3 text-base text-ink-amber-3">
			{{ __('Returned') }}: {{ sheet.return_note }}
		</p>
		<p v-if="sheet.status === 'Published'" class="mb-3 text-sm text-ink-gray-6">
			{{
				__(
					'A saved change must be approved again. Students see the old marks until then.'
				)
			}}
		</p>

		<div v-if="editing" class="mb-4 max-w-md space-y-3">
			<FormControl
				v-model="details.title"
				:label="__('Title')"
				variant="outline"
				autocomplete="off"
			/>
			<FormControl
				v-model="details.exam_date"
				:label="__('Date')"
				type="date"
				variant="outline"
			/>
			<FormControl
				v-model="details.syllabus"
				:label="__('Syllabus')"
				type="textarea"
				variant="outline"
			/>
			<div class="flex gap-2">
				<Button
					variant="solid"
					:disabled="!details.title.trim() || !details.exam_date"
					:loading="updater.loading"
					@click="saveDetails"
				>
					{{ __('Save details') }}
				</Button>
				<Button @click="editing = false">{{ __('Cancel') }}</Button>
			</div>
		</div>

		<div v-if="returning" class="mb-4 max-w-md space-y-2">
			<label class="block text-sm text-ink-gray-7">
				{{ __('What should be corrected?') }}
				<textarea
					v-model="note"
					rows="3"
					class="mt-1 w-full rounded-6 border bg-surface-base p-2 text-base"
				/>
			</label>
			<Button
				:disabled="!note.trim()"
				:loading="returner.loading"
				@click="sendBack"
			>
				{{ __('Send back') }}
			</Button>
		</div>

		<div v-if="!sheet.rows.length" class="text-base text-ink-gray-6">
			{{ __('This batch has no students.') }}
		</div>
		<div v-else class="overflow-x-auto">
			<table class="text-base">
				<thead>
					<tr class="border-b text-sm text-ink-gray-6">
						<th class="py-2 pe-4 text-start">{{ __('Student') }}</th>
						<th class="px-2 py-2">{{ __('Absent') }}</th>
						<th
							v-for="section in sheet.sections"
							:key="section.subject"
							class="px-2 py-2"
						>
							{{ section.subject }} ({{ section.max_marks }})
						</th>
					</tr>
				</thead>
				<tbody>
					<tr v-for="row in sheet.rows" :key="row.member" class="border-b">
						<td class="py-1 pe-4">
							<router-link
								class="text-ink-gray-9 hover:underline"
								:to="{
									name: 'ProgressReport',
									params: { batchName: sheet.batch, member: row.member },
								}"
							>
								{{ row.member_name }}
							</router-link>
						</td>
						<td class="px-2 py-1 text-center">
							<Checkbox
								:aria-label="`${row.member_name}, ${__('Absent')}`"
								:model-value="isAbsent(row)"
								:disabled="!sheet.can_edit"
								@update:model-value="setAbsent(row, $event)"
							/>
						</td>
						<td
							v-for="section in sheet.sections"
							:key="section.subject"
							class="px-2 py-1"
						>
							<input
								type="text"
								inputmode="decimal"
								class="w-20 rounded-6 border bg-surface-base px-2 py-1 text-center"
								:class="{ 'opacity-50': isAbsent(row) }"
								:aria-label="`${row.member_name}, ${section.subject}`"
								:value="valueOf(row, section.subject)"
								:readonly="!sheet.can_edit"
								@input="setValue(row, section.subject, $event)"
							/>
						</td>
					</tr>
				</tbody>
			</table>
			<p class="mt-2 text-sm text-ink-gray-6">
				{{ __('Type NT for a section the student does not take.') }}
			</p>
		</div>
	</div>
</template>

<script setup lang="ts">
import {
	Badge,
	Button,
	Checkbox,
	FormControl,
	createResource,
	toast,
	usePageMeta,
} from 'frappe-ui'
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import PageHeader from '@/components/Layouts/pages/PageHeader.vue'
import { sessionStore } from '@/stores/session'
import { resourceErrorMessage } from '@/utils/resource'
import {
	handled,
	statusTheme,
	type ExamStatus,
	type MarkCell,
} from '@/utils/exams'

type Row = {
	member: string
	member_name: string
	absent: boolean
	marks: Record<string, MarkCell>
}
type Sheet = {
	batch: string
	title: string
	status: ExamStatus
	return_note: string | null
	can_edit: boolean
	can_approve: boolean
	can_edit_details: boolean
	can_delete: boolean
	exam_date: string
	syllabus: string | null
	missing: number
	sections: { subject: string; max_marks: number }[]
	rows: Row[]
}
type Change =
	| { member: string; subject: string; value: string }
	| { member: string; absent: boolean }

const props = defineProps<{ examName: string }>()
const { brand } = sessionStore()

const sheet = ref<Sheet | null>(null)
const errorMessage = ref('')
const returning = ref(false)
const note = ref('')

// What was typed and differs from the server, keyed by member and then subject.
const values = reactive(new Map<string, { change: Change }>())
const dirty = computed(() => values.size > 0)
const keyOf = (member: string, subject = '') => `${member}\n${subject}`

const savedValue = (cell: MarkCell) => {
	if (cell.state === 'Scored') return String(cell.score)
	return cell.state === 'Not Taken' ? 'NT' : ''
}

function valueOf(row: Row, subject: string): string {
	const edit = values.get(keyOf(row.member, subject))?.change
	return edit && 'value' in edit ? edit.value : savedValue(row.marks[subject])
}

function isAbsent(row: Row): boolean {
	const edit = values.get(keyOf(row.member))?.change
	return edit && 'absent' in edit ? edit.absent : row.absent
}

function setValue(row: Row, subject: string, event: Event) {
	const value = (event.target as HTMLInputElement).value
	const key = keyOf(row.member, subject)
	if (value === savedValue(row.marks[subject])) values.delete(key)
	else values.set(key, { change: { member: row.member, subject, value } })
}

function setAbsent(row: Row, absent: boolean) {
	const key = keyOf(row.member)
	if (absent === row.absent) values.delete(key)
	else values.set(key, { change: { member: row.member, absent } })
}

const onError = (error: unknown) => toast.error(resourceErrorMessage(error))

const loader = createResource({
	url: 'lms.lms.exams.get_marks_sheet',
	onSuccess: (data: Sheet) => (sheet.value = data),
	onError: (error: unknown) =>
		(errorMessage.value = resourceErrorMessage(error)),
})
const reload = () => handled(loader.fetch({ exam: props.examName }))
reload()

// What is on its way to the server. A cell retyped meanwhile stays unsaved.
let sending: [string, Change][] = []

const saver = createResource({
	url: 'lms.lms.exams.save_marks',
	onSuccess: (data: Sheet) => {
		for (const [key, change] of sending)
			if (values.get(key)?.change === change) values.delete(key)
		sheet.value = data
		toast.success(__('Marks saved'))
	},
	onError,
})

function save() {
	sending = [...values].map(([key, edit]) => [key, edit.change])
	handled(
		saver.submit({
			exam: props.examName,
			cells: sending.map(([, change]) => change),
		})
	)
}

const afterDecision = {
	onSuccess: () => {
		returning.value = false
		note.value = ''
		reload()
	},
	onError,
}
const submitter = createResource({
	url: 'lms.lms.exams.submit_exam',
	...afterDecision,
})
const approver = createResource({
	url: 'lms.lms.exams.approve_exam',
	...afterDecision,
})
const returner = createResource({
	url: 'lms.lms.exams.return_exam',
	...afterDecision,
})
const sendBack = () =>
	handled(returner.submit({ exam: props.examName, note: note.value.trim() }))

const editing = ref(false)
const details = reactive({ title: '', exam_date: '', syllabus: '' })

function startEditing() {
	if (!sheet.value) return
	details.title = sheet.value.title
	details.exam_date = sheet.value.exam_date
	details.syllabus = sheet.value.syllabus ?? ''
	editing.value = true
}

const updater = createResource({
	url: 'lms.lms.exams.update_exam',
	onSuccess: (data: Sheet) => {
		sheet.value = data
		editing.value = false
		toast.success(__('Test updated'))
	},
	onError,
})
const saveDetails = () =>
	handled(updater.submit({ exam: props.examName, ...details }))

const router = useRouter()
const deleter = createResource({
	url: 'lms.lms.exams.delete_exam',
	onSuccess: () => router.replace({ name: 'Exams' }),
	onError,
})

function remove() {
	if (window.confirm(__('Delete this test? This cannot be undone.')))
		handled(deleter.submit({ exam: props.examName }))
}

const canSubmit = computed(() =>
	['Draft', 'Announced'].includes(sheet.value?.status ?? '')
)
const canDecide = computed(
	() => sheet.value?.can_approve && sheet.value.status === 'Awaiting Approval'
)

const warnIfUnsaved = (event: BeforeUnloadEvent) => {
	if (dirty.value) event.preventDefault()
}
onMounted(() => window.addEventListener('beforeunload', warnIfUnsaved))
onBeforeUnmount(() => window.removeEventListener('beforeunload', warnIfUnsaved))
onBeforeRouteLeave(
	() => !dirty.value || window.confirm(__('Leave without saving these marks?'))
)

const breadcrumbs = computed(() => [
	{ label: __('Tests'), route: { name: 'Exams' } },
	{
		label: sheet.value?.title ?? props.examName,
		route: { name: 'ExamMarks', params: { examName: props.examName } },
	},
])

usePageMeta(() => ({
	title: sheet.value?.title ?? __('Tests'),
	icon: brand.favicon,
}))
</script>
