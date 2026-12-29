import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const server = vi.hoisted(() => ({
	data: {} as Record<string, unknown>,
	errors: {} as Record<string, unknown>,
	calls: [] as { url: string; params?: any }[],
}))

vi.mock('frappe-ui', async () => {
	const actual = (await vi.importActual('frappe-ui')) as Record<string, unknown>
	return {
		...actual,
		toast: { error: () => {}, success: () => {} },
		usePageMeta: () => {},
		createResource: (options: any) => {
			const resource = {
				data: null as unknown,
				loading: false,
				fetch(params?: unknown) {
					server.calls.push({ url: options.url, params })
					if (options.url in server.errors) {
						options.onError?.(server.errors[options.url])
						return Promise.reject(server.errors[options.url])
					} else if (options.url in server.data) {
						resource.data = server.data[options.url]
						options.onSuccess?.(resource.data)
					}
					return Promise.resolve(resource.data)
				},
				submit: (params?: unknown) => resource.fetch(params),
				reload: () => resource.fetch(),
			}
			if (options.auto) resource.fetch()
			return resource
		},
	}
})
vi.mock('@/stores/session', () => ({
	sessionStore: () => ({ brand: { favicon: '' } }),
}))

vi.stubGlobal('__', (text: string) => text)

import { FormControl } from 'frappe-ui'
import Exams from '@/pages/Exams/Exams.vue'
import NewExamForm from '@/pages/Exams/NewExamForm.vue'

const LIST = 'lms.lms.exams.list_exams'
const MINE = 'lms.lms.exams.my_results'
const BATCHES = 'lms.lms.exams.exam_batches'
const CREATE = 'lms.lms.exams.create_exam'

async function render(component: any) {
	const router = createRouter({
		history: createMemoryHistory(),
		routes: [
			{ path: '/tests', name: 'Exams', component: { template: '<div/>' } },
			{
				path: '/tests/:examName',
				name: 'ExamMarks',
				component: { template: '<div/>' },
			},
			{
				path: '/tests/progress/:batchName/:member',
				name: 'ProgressReport',
				component: { template: '<div/>' },
			},
		],
	})
	router.push('/tests')
	await router.isReady()
	const wrapper = mount(component, {
		global: {
			plugins: [router],
			mocks: { __: (text: string) => text },
			stubs: {
				PageHeader: { template: '<div><slot name="actions" /></div>' },
				FormShell: { template: '<div><slot /><slot name="actions" /></div>' },
			},
		},
	})
	await flushPromises()
	return wrapper
}

beforeEach(() => {
	server.data = {}
	server.errors = {}
	server.calls = []
})

describe('tests list', () => {
	it('shows my results without a rank column to a student', async () => {
		server.errors[LIST] = { exc_type: 'PermissionError' }
		server.data[MINE] = [
			{
				exam: 'e1',
				batch: 'b1',
				member: 's@x.com',
				title: 'January test',
				exam_date: '2027-01-10',
				absent: false,
				total: 41,
				out_of: 50,
				percentage: 82,
				change: 4,
				sections: [
					{ subject: 'Maths', max_marks: 25, state: 'Scored', score: 21 },
					{ subject: 'English', max_marks: 25, state: 'Scored', score: 20 },
				],
			},
		]
		const wrapper = await render(Exams)
		const text = wrapper.text()
		for (const shown of [
			'January test',
			'Maths',
			'21 / 25',
			'41 / 50',
			'82%',
			'+4',
		])
			expect(text).toContain(shown)
		expect(text).not.toContain('Rank')
		expect(text).not.toContain('New test')
	})

	it('shows New test to staff', async () => {
		server.data[LIST] = [
			{
				name: 'e1',
				title: 'January test',
				batch_title: 'Class 10 A',
				exam_date: '2027-01-10',
				status: 'Draft',
			},
		]
		const wrapper = await render(Exams)
		const text = wrapper.text()
		for (const shown of ['New test', 'January test', 'Class 10 A', 'Draft'])
			expect(text).toContain(shown)
		expect(server.calls.map((c) => c.url)).not.toContain(MINE)
	})
})

describe('new test form', () => {
	const field = (wrapper: any, label: string) =>
		wrapper
			.findAllComponents(FormControl)
			.find(
				(control: any) =>
					control.props('label') === label ||
					control.attributes('label') === label
			)

	async function set(wrapper: any, label: string, value: unknown) {
		field(wrapper, label).vm.$emit('update:modelValue', value)
		await flushPromises()
	}

	const sent = () => server.calls.filter((c) => c.url === CREATE).at(-1)?.params

	const save = async (wrapper: any) => {
		await wrapper.find('[data-testid="new-exam-save"]').trigger('click')
		await flushPromises()
	}

	it('monthly kind sends no sections; other kind sends the typed sections', async () => {
		server.data[BATCHES] = [{ name: 'b1', title: 'Class 10 A' }]
		const wrapper = await render(NewExamForm)
		await set(wrapper, 'Batch', 'b1')
		await set(wrapper, 'Title', 'January test')
		await set(wrapper, 'Date', '2027-01-10')
		await save(wrapper)
		expect(sent()).toMatchObject({
			batch: 'b1',
			title: 'January test',
			kind: 'Monthly',
		})
		expect(sent().sections).toBeUndefined()

		await set(wrapper, 'Kind', 'Other')
		await set(wrapper, 'Subject', 'Physics')
		await set(wrapper, 'Maximum marks', '40')
		await save(wrapper)
		expect(sent().sections).toEqual([{ subject: 'Physics', max_marks: 40 }])
	})
})
