<template>
	<Dialog v-model="open" :title="__('Register')" size="md" @after-leave="reset">
		<template #default>
			<div class="flex flex-col items-center gap-5">
				<img
					:src="gradexLogo"
					alt="Gradex Classes"
					class="h-28 w-28 object-contain"
				/>

				<p
					v-if="serverError"
					class="w-full text-p-sm text-ink-red-4"
					role="alert"
				>
					{{ serverError }}
				</p>

				<!-- Step 1: mobile number -->
				<form
					v-if="step === 'mobile'"
					class="flex w-full flex-col gap-4"
					novalidate
					@submit.prevent="requestOtp"
				>
					<h2 class="text-xl-semibold text-ink-gray-9">
						{{ __('Please enter your Mobile Number') }}
					</h2>
					<FormControl
						v-model="mobile"
						type="text"
						inputmode="tel"
						autocomplete="tel-national"
						:label="__('Mobile number')"
						:placeholder="__('E.g 9877654335')"
						:error="mobileTouched ? mobileError : undefined"
						@blur="mobileTouched = true"
					>
						<template #prefix>
							<span class="text-p-base text-ink-gray-6">+91</span>
						</template>
					</FormControl>
					<p class="text-p-sm text-ink-gray-5">
						{{
							__(
								'Enter a 10-digit mobile number. We will send an OTP on WhatsApp.',
							)
						}}
					</p>
					<Button
						type="submit"
						variant="solid"
						size="md"
						class="w-full"
						:label="__('Get OTP')"
						:disabled="!mobileValid || busy"
						:loading="busy"
					/>
				</form>

				<!-- Step 2: OTP -->
				<form
					v-else-if="step === 'otp'"
					class="flex w-full flex-col gap-4"
					novalidate
					@submit.prevent="verifyOtp"
				>
					<h2 class="text-xl-semibold text-ink-gray-9">
						{{ __('Enter the OTP') }}
					</h2>
					<p class="text-p-sm text-ink-gray-6">
						{{ __('We sent a 6-digit code on WhatsApp to +91 {0}.', [mobile]) }}
					</p>
					<FormControl
						v-model="otp"
						type="text"
						inputmode="numeric"
						autocomplete="one-time-code"
						maxlength="6"
						:label="__('OTP')"
						:placeholder="__('6-digit code')"
					/>
					<Button
						type="submit"
						variant="solid"
						size="md"
						class="w-full"
						:label="__('Verify')"
						:disabled="!otpValid || busy"
						:loading="busy"
					/>
					<button
						type="button"
						class="self-center text-p-sm text-ink-gray-7 underline disabled:opacity-50"
						:disabled="busy"
						@click="requestOtp"
					>
						{{ __('Resend OTP') }}
					</button>
				</form>

				<!-- Step 3: student details -->
				<form
					v-else-if="step === 'details'"
					class="flex w-full flex-col gap-4"
					novalidate
					@submit.prevent="submitDetails"
				>
					<h2 class="text-xl-semibold text-ink-gray-9">
						{{ __('Tell us about yourself') }}
					</h2>
					<FormControl
						v-model="details.full_name"
						type="text"
						:label="__('Student name')"
						autocomplete="name"
						:required="true"
					/>
					<FormControl
						v-model="details.student_class"
						type="select"
						:label="__('Class')"
						:required="true"
						:options="classOptions"
					/>
					<FormControl
						v-model="details.city"
						type="select"
						:label="__('City')"
						:required="true"
						:options="cityOptions"
					/>
					<FormControl
						v-model="details.program"
						type="select"
						:label="__('Programme you are interested in')"
						:required="true"
						:options="programOptions"
					/>
					<Button
						type="submit"
						variant="solid"
						size="md"
						class="w-full"
						:label="__('Register')"
						:disabled="!detailsValid || busy"
						:loading="busy"
					/>
				</form>
			</div>
		</template>
	</Dialog>
</template>

<script setup lang="ts">
import { Button, Dialog, FormControl, call } from 'frappe-ui'
import { computed, reactive, ref, watch } from 'vue'
import gradexLogo from '@/assets/images/gradex-logo.png'

const open = defineModel<boolean>({ default: false })

type Step = 'mobile' | 'otp' | 'details'
const step = ref<Step>('mobile')
const busy = ref(false)
const serverError = ref('')

const mobile = ref('')
const mobileTouched = ref(false)
const otp = ref('')
const details = reactive({
	full_name: '',
	student_class: '',
	city: '',
	program: '',
})

// Options are placeholders until the class, city and programme lists come from the server.
const classOptions = [
	{ label: 'Class 10', value: 'Class 10' },
	{ label: 'Class 12', value: 'Class 12' },
]
const cityOptions = [{ label: 'Other', value: 'Other' }]
const programOptions = [
	{ label: 'Online courses', value: 'Online' },
	{ label: 'Classroom courses', value: 'Classroom' },
]

const digits = computed(() => mobile.value.replace(/[\s\-()]/g, ''))
const mobileValid = computed(() => /^[6-9]\d{9}$/.test(digits.value))
const mobileError = computed(() =>
	mobileValid.value ? undefined : __('Enter a 10-digit mobile number'),
)
const otpValid = computed(() => /^\d{6}$/.test(otp.value.trim()))
const detailsValid = computed(
	() =>
		Boolean(details.full_name.trim()) &&
		Boolean(details.student_class) &&
		Boolean(details.city) &&
		Boolean(details.program),
)

async function requestOtp() {
	mobileTouched.value = true
	if (!mobileValid.value) return
	busy.value = true
	serverError.value = ''
	try {
		await call('lms.lms.registration.send_registration_otp', {
			contact_number: digits.value,
		})
		step.value = 'otp'
	} catch (error: unknown) {
		serverError.value = errorText(
			error,
			__('Could not send the OTP. Try again.'),
		)
	} finally {
		busy.value = false
	}
}

async function verifyOtp() {
	if (!otpValid.value) return
	busy.value = true
	serverError.value = ''
	try {
		await call('lms.lms.registration.verify_registration_otp', {
			contact_number: digits.value,
			otp: otp.value.trim(),
		})
		step.value = 'details'
	} catch (error: unknown) {
		serverError.value = errorText(error, __('Incorrect OTP. Try again.'))
	} finally {
		busy.value = false
	}
}

async function submitDetails() {
	if (!detailsValid.value) return
	busy.value = true
	serverError.value = ''
	try {
		await call('lms.lms.registration.submit_registration', {
			full_name: details.full_name.trim(),
			contact_number: digits.value,
			student_class: details.student_class,
			city: details.city,
			wants_online: details.program === 'Online' ? 1 : 0,
			wants_classroom: details.program === 'Classroom' ? 1 : 0,
		})
		open.value = false
		window.location.assign('/lms/courses')
	} catch (error: unknown) {
		serverError.value = errorText(
			error,
			__('Could not save your details. Please try again.'),
		)
	} finally {
		busy.value = false
	}
}

function errorText(error: unknown, fallback: string): string {
	const message =
		(error as { messages?: string[]; message?: string })?.messages?.[0] ??
		(error as { message?: string })?.message
	return message || fallback
}

function reset() {
	step.value = 'mobile'
	mobile.value = ''
	mobileTouched.value = false
	otp.value = ''
	serverError.value = ''
	Object.assign(details, {
		full_name: '',
		student_class: '',
		city: '',
		program: '',
	})
}

watch(open, (value) => {
	if (value) reset()
})
</script>
