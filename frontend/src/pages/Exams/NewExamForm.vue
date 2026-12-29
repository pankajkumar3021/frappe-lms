<template>
	<FormShell :title="__('New test')" size="xl" @close="close">
		<template #default>
			<div class="grid grid-cols-1 gap-4 md:grid-cols-2">
				<FormControl
					v-model="exam.batch"
					:label="__('Batch')"
					type="select"
					:options="batchOptions"
					:required="true"
					variant="outline"
				/>
				<FormControl
					v-model="exam.title"
					:label="__('Title')"
					:required="true"
					variant="outline"
					autocomplete="off"
				/>
				<FormControl
					v-model="exam.kind"
					:label="__('Kind')"
					type="select"
					:options="['Monthly', 'Other']"
					variant="outline"
				/>
				<FormControl
					v-model="exam.exam_date"
					:label="__('Date')"
					type="date"
					:required="true"
					variant="outline"
				/>
				<FormControl
					v-model="exam.syllabus"
					:label="__('Syllabus')"
					type="textarea"
					variant="outline"
					class="md:col-span-2"
				/>
			</div>

			<p v-if="exam.kind === 'Monthly'" class="mt-4 text-sm text-ink-gray-6">
				{{
					__('A monthly test gets one section for each subject of the class.')
				}}
			</p>
			<div v-else class="mt-4 space-y-2">
				<div
					v-for="(section, index) in sections"
					:key="index"
					class="flex items-end gap-2"
				>
					<FormControl
						v-model="section.subject"
						:label="__('Subject')"
						variant="outline"
						class="flex-1"
					/>
					<FormControl
						v-model="section.max_marks"
						:label="__('Maximum marks')"
						type="number"
						variant="outline"
						class="w-36"
					/>
					<Button
						v-if="sections.length > 1"
						variant="ghost"
						:aria-label="__('Remove section')"
						@click="sections.splice(index, 1)"
					>
						<span class="lucide-x size-4" />
					</Button>
				</div>
				<Button variant="subtle" @click="addSection">
					{{ __('Add section') }}
				</Button>
			</div>
		</template>
		<template #actions>
			<div class="flex justify-end">
				<Button
					data-testid="new-exam-save"
					variant="solid"
					:loading="creator.loading"
					@click="save"
				>
					{{ __('Create') }}
				</Button>
			</div>
		</template>
	</FormShell>
</template>

<script setup lang="ts">
import { Button, FormControl, createResource, toast } from 'frappe-ui'
import { computed, reactive, ref } from 'vue'
import FormShell from '@/components/FormShell.vue'
import { useFormRoute } from '@/composables/useFormRoute'
import { resourceErrorMessage } from '@/utils/resource'
import { handled } from '@/utils/exams'

const { close } = useFormRoute({ name: 'Exams' })

const exam = reactive({
	batch: '',
	title: '',
	kind: 'Monthly',
	exam_date: '',
	syllabus: '',
})
const sections = ref([{ subject: '', max_marks: '25' }])
const addSection = () => sections.value.push({ subject: '', max_marks: '25' })

const batches = createResource({
	url: 'lms.lms.exams.exam_batches',
	auto: true,
})
const batchOptions = computed(() =>
	((batches.data as { name: string; title: string }[] | null) ?? []).map(
		(batch) => ({ label: batch.title, value: batch.name })
	)
)

const creator = createResource({
	url: 'lms.lms.exams.create_exam',
	onSuccess: () => close(),
	onError: (error: unknown) => toast.error(resourceErrorMessage(error)),
})

function save() {
	if (!exam.batch || !exam.title.trim() || !exam.exam_date) {
		toast.error(__('Batch, title and date are required.'))
		return
	}
	const request = creator.submit({
		...exam,
		...(exam.kind === 'Monthly'
			? {}
			: {
					sections: sections.value.map((section) => ({
						subject: section.subject.trim(),
						max_marks: Number(section.max_marks),
					})),
			  }),
	})
	handled(request)
}
</script>
