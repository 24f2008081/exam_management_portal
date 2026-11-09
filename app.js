const { createApp } = Vue;
 
// Blank forms. These are used for the initial state and to reset a form
// after saving, so the defaults only live in one place.
 
const emptyCourse = () => ({
  course_code: '',
  course_name: '',
  description: '',
  status: 'ACTIVE'
});
 
const emptyUser = () => ({
  name: '',
  email: '',
  password: '',
  department: '',
  contact: ''
});
 
const emptyExam = () => ({
  course_id: '',
  name: '',
  exam_type: 'Viva',
  duration_minutes: 15,
  max_marks: 100,
  slot_creation_start: '',
  slot_creation_end: '',
  booking_start: '',
  booking_end: '',
  examiner_ids: [],
  instructions: ''
});
 
const emptySlot = () => ({
  examination_id: '',
  slot_date: '',
  start_time: '',
  end_time: '',
  capacity: 1,
  meeting_link: ''
});
 
const emptyRubric = () => ({
  criterion_name: '',
  max_marks: 0,
  weightage: 0,
  description: ''
});
 
const DATE_FIELDS = [
  'slot_creation_start',
  'slot_creation_end',
  'booking_start',
  'booking_end'
];
 
 
createApp({
  data() {
    return {
      user: null,
      mode: 'login',
      page: 'dashboard',
      busy: false,
 
      message: '',
      messageType: 'alert-info',
 
      query: '',
      examTypeFilter: '',
 
      auth: { name: '', email: '', password: '' },
 
      stats: {},
 
      courses: [],
      users: [],
      examiners: [],
      exams: [],
      slots: [],
      bookings: [],
 
      // index.html reads reports.reports and reports.most_active_examiners
      reports: { reports: [], most_active_examiners: [] },
 
      results: [],
      history: [],
      profile: {},
      examinerStats: {},
 
      course: emptyCourse(),
      editingCourse: null,
 
      newUser: emptyUser(),
 
      exam: emptyExam(),
      editingExam: null,
 
      slot: emptySlot(),
 
      rubricExam: null,
      rubricModal: false,
      rubrics: [],
      rubric: emptyRubric(),
      editingRubric: null,
 
      selectedBooking: null,
      evaluationModal: false,
      evalRubrics: [],
      evalScores: {},
      remarks: '',
 
      exportTask: '',
      exportTimer: null,
 
      adminTargetSlots: [],
      statusRefreshTimer: null
    };
  },
 
  computed: {
    pages() {
      const pages = {
        ADMIN: [
          { id: 'dashboard', label: 'Dashboard' },
          { id: 'courses', label: 'Courses' },
          { id: 'users', label: 'Users & examiners' },
          { id: 'examinations', label: 'Examinations' },
          { id: 'slots', label: 'All slots' },
          { id: 'bookings', label: 'All bookings' },
          { id: 'reports', label: 'Reports' }
        ],
        EXAMINER: [
          { id: 'dashboard', label: 'Dashboard' },
          { id: 'myexams', label: 'My examinations' },
          { id: 'myslots', label: 'My slots' },
          { id: 'bookings', label: 'Student bookings' }
        ],
        STUDENT: [
          { id: 'dashboard', label: 'Dashboard' },
          { id: 'browse', label: 'Browse examinations' },
          { id: 'mybookings', label: 'My bookings & history' },
          { id: 'results', label: 'Results' },
          { id: 'profile', label: 'Profile' }
        ]
      };
 
      return pages[this.user?.role] || [];
    },
 
    pageTitle() {
      return this.pages.find(p => p.id === this.page)?.label || 'ExamFlow';
    }
  },
 
  async mounted() {
    await this.restore();
 
    // keep the page fresh (exam status changes, new bookings, ...),
    // but don't reload underneath an open modal
    this.statusRefreshTimer = setInterval(() => {
      if (this.user && !this.rubricModal && !this.evaluationModal) {
        this.load();
      }
    }, 8000);
  },
 
  beforeUnmount() {
    this.stopRefreshTimer();
    this.stopExportTimer();
  },
 
  methods: {
 
    // ---------- helpers ----------
 
    async api(url, options = {}) {
      const response = await fetch(url, {
        ...options,
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          ...(options.headers || {})
        }
      });
 
      let data = {};
 
      try {
        data = await response.json();
      } catch (_) {
        data = {};
      }
 
      if (!response.ok) {
        throw new Error(data.error || `Request failed (${response.status})`);
      }
 
      return data;
    },
 
    notify(message, type = 'alert-info') {
      this.message = message;
      this.messageType = type;
    },
 
    stopRefreshTimer() {
      if (this.statusRefreshTimer) {
        clearInterval(this.statusRefreshTimer);
        this.statusRefreshTimer = null;
      }
    },
 
    stopExportTimer() {
      if (this.exportTimer) {
        clearInterval(this.exportTimer);
        this.exportTimer = null;
      }
    },
 
    // ---------- authentication ----------
 
    async restore() {
      try {
        const d = await this.api('/api/auth/me');
 
        this.user = d.user;
        this.page = this.pages[0].id;
 
        await this.load();
      } catch (_) {
        this.user = null;
      }
    },
 
    async submitAuth() {
      this.busy = true;
 
      try {
        if (this.mode === 'register') {
          await this.api('/api/auth/register', {
            method: 'POST',
            body: JSON.stringify(this.auth)
          });
 
          this.notify('Student registration successful. Sign in now.', 'alert-success');
          this.mode = 'login';
        } else {
          const d = await this.api('/api/auth/login', {
            method: 'POST',
            body: JSON.stringify(this.auth)
          });
 
          this.user = d.user;
          this.page = this.pages[0].id;
 
          await this.load();
          this.notify('Welcome!', 'alert-success');
        }
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      } finally {
        this.busy = false;
      }
    },
 
    async logout() {
      try {
        await this.api('/api/auth/logout', { method: 'POST' });
      } finally {
        this.stopExportTimer();
        this.stopRefreshTimer();
 
        this.exportTask = '';
        this.user = null;
        this.message = '';
        this.page = 'dashboard';
      }
    },
 
    // ---------- navigation ----------
 
    async go(page) {
      this.page = page;
      this.query = '';
 
      await this.load();
    },
 
    // ---------- loading data for the current page ----------
 
    async load() {
      if (!this.user) return;
 
      try {
        const role = this.user.role;
 
        if (role === 'ADMIN') await this.loadAdmin();
        if (role === 'EXAMINER') await this.loadExaminer();
        if (role === 'STUDENT') await this.loadStudent();
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async loadAdmin() {
      if (this.page === 'dashboard') {
        this.stats = await this.api('/api/admin/dashboard');
      }
 
      if (this.page === 'courses') {
        this.courses = (await this.api('/api/admin/courses')).courses;
      }
 
      if (this.page === 'users') {
        this.users = (await this.api('/api/admin/users')).users;
      }
 
      // these three pages share the same data
      if (['examinations', 'slots', 'bookings'].includes(this.page)) {
        const [courses, exams, examiners, slots, bookings] = await Promise.all([
          this.api('/api/admin/courses'),
          this.api('/api/admin/examinations'),
          this.api('/api/admin/examiners'),
          this.api('/api/admin/slots'),
          this.api('/api/admin/bookings')
        ]);
 
        this.courses = courses.courses;
        this.exams = exams.examinations;
        this.examiners = examiners.examiners;
        this.slots = slots.slots;
        this.bookings = bookings.bookings;
      }
 
      if (this.page === 'reports') {
        // keep the whole response object, the template uses both keys
        this.reports = await this.api('/api/admin/reports');
      }
    },
 
    async loadExaminer() {
      if (this.page === 'dashboard') {
        this.examinerStats = await this.api('/api/examiner/dashboard');
      }
 
      if (this.page === 'myexams') {
        this.exams = (await this.api('/api/examiner/examinations')).examinations;
      }
 
      if (this.page === 'myslots') {
        const [ex, sl] = await Promise.all([
          this.api('/api/examiner/examinations'),
          this.api('/api/examiner/slots')
        ]);
 
        this.exams = ex.examinations;
        this.slots = sl.slots;
      }
 
      if (this.page === 'bookings') {
        this.bookings = (await this.api('/api/examiner/bookings')).bookings;
      }
    },
 
    async loadStudent() {
      if (this.page === 'dashboard') {
        this.stats = await this.api('/api/student/dashboard');
      }
 
      if (this.page === 'browse') {
        this.exams = (await this.api('/api/student/examinations')).examinations;
      }
 
      if (this.page === 'mybookings') {
        const [b, h] = await Promise.all([
          this.api('/api/student/bookings'),
          this.api('/api/student/history')
        ]);
 
        this.bookings = b.bookings;
        this.history = h.history;
      }
 
      if (this.page === 'results') {
        this.results = (await this.api('/api/student/results')).results;
      }
 
      if (this.page === 'profile') {
        this.profile = (await this.api('/api/student/profile')).user;
      }
    },
 
    // ---------- search ----------
 
    async search() {
      try {
        const q = encodeURIComponent(this.query);
        const type = this.examTypeFilter
          ? `&exam_type=${encodeURIComponent(this.examTypeFilter)}`
          : '';
 
        const role = this.user.role;
 
        if (role === 'ADMIN' && this.page === 'users') {
          this.users = (await this.api(`/api/admin/users?q=${q}`)).users;
        }
 
        if (role === 'ADMIN' && this.page === 'examinations') {
          this.exams = (await this.api(`/api/admin/examinations?q=${q}`)).examinations;
        }
 
        if (role === 'ADMIN' && this.page === 'slots') {
          this.slots = (await this.api(`/api/admin/slots?q=${q}`)).slots;
        }
 
        if (role === 'ADMIN' && this.page === 'bookings') {
          this.bookings = (await this.api(`/api/admin/bookings?q=${q}`)).bookings;
        }
 
        if (role === 'STUDENT' && this.page === 'browse') {
          this.exams = (
            await this.api(`/api/student/examinations?q=${q}${type}`)
          ).examinations;
        }
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- courses ----------
 
    async saveCourse() {
      try {
        const editing = this.editingCourse;
 
        await this.api(
          editing ? `/api/admin/courses/${editing}` : '/api/admin/courses',
          {
            method: editing ? 'PUT' : 'POST',
            body: JSON.stringify(this.course)
          }
        );
 
        this.course = emptyCourse();
        this.editingCourse = null;
 
        await this.load();
        this.notify(editing ? 'Course updated.' : 'Course created.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    editCourse(c) {
      this.editingCourse = c.id;
 
      this.course = {
        course_code: c.course_code,
        course_name: c.course_name,
        description: c.description,
        status: c.status
      };
 
      window.scrollTo({ top: 0, behavior: 'smooth' });
    },
 
    async deleteCourse(c) {
      if (!confirm(`Deactivate course ${c.course_code}? Existing history will be retained.`)) {
        return;
      }
 
      try {
        await this.api(`/api/admin/courses/${c.id}`, { method: 'DELETE' });
 
        await this.load();
        this.notify('Course deactivated.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- users and examiners ----------
 
    async addExaminer() {
      try {
        await this.api('/api/admin/users', {
          method: 'POST',
          body: JSON.stringify({ ...this.newUser, role: 'EXAMINER' })
        });
 
        this.newUser = emptyUser();
 
        await this.load();
        this.notify('Examiner account created.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async toggleUser(u) {
      try {
        await this.api(`/api/admin/users/${u.id}/status`, {
          method: 'PATCH',
          body: JSON.stringify({
            status: u.status === 'ACTIVE' ? 'INACTIVE' : 'ACTIVE'
          })
        });
 
        await this.load();
        this.notify('Examiner status updated.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async editUser(u) {
      // cancelling any prompt aborts the whole edit
      const name = prompt('Name', u.name);
      if (name === null) return;
 
      const email = prompt('Email', u.email);
      if (email === null) return;
 
      const department = prompt('Department', u.department || '');
      if (department === null) return;
 
      const contact = prompt('Contact', u.contact || '');
      if (contact === null) return;
 
      try {
        await this.api(`/api/admin/users/${u.id}`, {
          method: 'PUT',
          body: JSON.stringify({ ...u, name, email, department, contact })
        });
 
        await this.load();
        this.notify('Examiner updated.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- examinations ----------
 
    blankExam() {
      this.editingExam = null;
      this.exam = emptyExam();
    },
 
    async saveExam() {
      try {
        const payload = {
          ...this.exam,
          course_id: Number(this.exam.course_id),
          examiner_ids: this.exam.examiner_ids.map(Number)
        };
 
        // datetime-local inputs give "2026-11-07T10:00"
        for (const k of DATE_FIELDS) {
          if (payload[k]) {
            payload[k] = payload[k].replace('T', ' ');
          }
        }
 
        const editing = this.editingExam;
 
        await this.api(
          editing ? `/api/admin/examinations/${editing}` : '/api/admin/examinations',
          {
            method: editing ? 'PUT' : 'POST',
            body: JSON.stringify(payload)
          }
        );
 
        // when editing, the examiner list is saved separately
        if (editing) {
          await this.api(`/api/admin/examinations/${editing}/examiners`, {
            method: 'PUT',
            body: JSON.stringify({ examiner_ids: payload.examiner_ids })
          });
        }
 
        this.blankExam();
 
        await this.load();
        this.notify(
          editing ? 'Examination updated.' : 'Examination created.',
          'alert-success'
        );
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    editExam(e) {
      this.editingExam = e.id;
 
      // the server stores "2026-11-07 10:00", the input wants a "T"
      const toInput = value => (value || '').replace(' ', 'T');
 
      this.exam = {
        course_id: String(e.course_id),
        name: e.name,
        exam_type: e.exam_type,
        duration_minutes: e.duration_minutes,
        max_marks: e.max_marks,
        slot_creation_start: toInput(e.slot_creation_start),
        slot_creation_end: toInput(e.slot_creation_end),
        booking_start: toInput(e.booking_start),
        booking_end: toInput(e.booking_end),
        examiner_ids: [...(e.examiner_ids || [])],
        instructions: e.instructions || ''
      };
 
      window.scrollTo({ top: 0, behavior: 'smooth' });
    },
 
    async deleteExam(e) {
      if (!confirm(`Delete ${e.name}? Exams with booking history cannot be permanently deleted.`)) {
        return;
      }
 
      try {
        await this.api(`/api/admin/examinations/${e.id}`, { method: 'DELETE' });
 
        await this.load();
        this.notify('Examination deleted.', 'alert-success');
      } catch (err) {
        this.notify(err.message, 'alert-danger');
      }
    },
 
    nextStatus(s) {
      return {
        DRAFT: 'SLOT_CREATION',
        SLOT_CREATION: 'BOOKING_OPEN',
        BOOKING_OPEN: 'CLOSED',
        CLOSED: 'COMPLETED'
      }[s] || '';
    },
 
    async changeStatus(e) {
      const next = this.nextStatus(e.status);
 
      if (!next) return;
      if (!confirm(`Move ${e.name} from ${e.status} to ${next}?`)) return;
 
      try {
        await this.api(`/api/admin/examinations/${e.id}/status`, {
          method: 'PATCH',
          body: JSON.stringify({ status: next })
        });
 
        await this.load();
        this.notify(`Status changed to ${next}.`, 'alert-success');
      } catch (err) {
        this.notify(err.message, 'alert-danger');
      }
    },
 
    // ---------- rubrics ----------
 
    async refreshRubrics() {
      this.rubrics = (
        await this.api(`/api/admin/examinations/${this.rubricExam.id}/rubrics`)
      ).rubrics;
    },
 
    async openRubrics(e) {
      this.rubricExam = e;
      this.rubricModal = true;
      this.editingRubric = null;
      this.rubric = emptyRubric();
 
      try {
        await this.refreshRubrics();
      } catch (err) {
        this.notify(err.message, 'alert-danger');
      }
    },
 
    async saveRubric() {
      try {
        const editing = this.editingRubric;
 
        await this.api(
          editing
            ? `/api/admin/rubrics/${editing}`
            : `/api/admin/examinations/${this.rubricExam.id}/rubrics`,
          {
            method: editing ? 'PUT' : 'POST',
            body: JSON.stringify(this.rubric)
          }
        );
 
        this.editingRubric = null;
        this.rubric = emptyRubric();
 
        await this.refreshRubrics();
        this.notify('Rubric saved.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    editRubric(r) {
      this.editingRubric = r.id;
 
      this.rubric = {
        criterion_name: r.criterion_name,
        max_marks: r.max_marks,
        weightage: r.weightage,
        description: r.description
      };
    },
 
    async deleteRubric(r) {
      if (!confirm(`Delete rubric ${r.criterion_name}?`)) return;
 
      try {
        await this.api(`/api/admin/rubrics/${r.id}`, { method: 'DELETE' });
 
        await this.refreshRubrics();
        this.notify('Rubric deleted.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async publishResults(e) {
      try {
        await this.api(`/api/admin/examinations/${e.id}/publish-results`, {
          method: 'POST'
        });
 
        await this.load();
        this.notify('Results published.', 'alert-success');
      } catch (err) {
        this.notify(err.message, 'alert-danger');
      }
    },
 
    // ---------- admin: slots and bookings ----------
 
    // "id: name" lines for the prompt() dialogs
    activeExaminerChoices() {
      return this.examiners
        .filter(x => x.status === 'ACTIVE')
        .map(x => `${x.id}: ${x.name}`)
        .join('\n');
    },
 
    async adminEditSlot(s) {
      const date = prompt('New date (YYYY-MM-DD)', s.slot_date);
      if (date === null) return;
 
      const start = prompt('New start time (HH:MM)', s.start_time);
      if (start === null) return;
 
      const end = prompt('New end time (HH:MM)', s.end_time);
      if (end === null) return;
 
      const capacity = prompt('Capacity', s.capacity);
      if (capacity === null) return;
 
      const examiner_id = prompt(
        `Assigned examiner ID (must already be assigned to this exam):\n${this.activeExaminerChoices()}`,
        String(s.examiner_id)
      );
      if (examiner_id === null) return;
 
      try {
        await this.api(`/api/admin/slots/${s.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            slot_date: date,
            start_time: start,
            end_time: end,
            capacity: Number(capacity),
            examiner_id: Number(examiner_id)
          })
        });
 
        await this.load();
        this.notify('Slot rescheduled.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async adminCancelSlot(s) {
      if (!confirm('Cancel this slot and its active bookings?')) return;
 
      try {
        await this.api(`/api/admin/slots/${s.id}`, { method: 'DELETE' });
 
        await this.load();
        this.notify('Slot cancelled.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async adminReassign(b) {
      const id = prompt(
        `Enter examiner ID to assign:\n${this.activeExaminerChoices()}`,
        String(b.examiner_id)
      );
 
      if (!id) return;
 
      try {
        await this.api(`/api/admin/bookings/${b.booking_id}/reassign-examiner`, {
          method: 'PUT',
          body: JSON.stringify({ examiner_id: Number(id) })
        });
 
        await this.load();
        this.notify('Examiner reassigned.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async adminReschedule(b) {
      // other slots of the same exam that aren't cancelled
      const choices = this.slots
        .filter(s =>
          s.examination_id === b.examination_id &&
          s.id !== b.slot_id &&
          s.status !== 'CANCELLED'
        )
        .map(s => `${s.id}: ${s.slot_date} ${s.start_time}-${s.end_time} (${s.examiner_name})`)
        .join('\n');
 
      if (!choices) {
        this.notify('No alternative slots found for this examination.', 'alert-warning');
        return;
      }
 
      const id = prompt(`Enter target slot ID:\n${choices}`);
 
      if (!id) return;
 
      try {
        await this.api(`/api/admin/bookings/${b.booking_id}/reschedule`, {
          method: 'PUT',
          body: JSON.stringify({ slot_id: Number(id) })
        });
 
        await this.load();
        this.notify('Booking rescheduled.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async adminCancelBooking(b) {
      if (!confirm(`Cancel booking for ${b.student_name}?`)) return;
 
      try {
        await this.api(`/api/admin/bookings/${b.booking_id}`, { method: 'DELETE' });
 
        await this.load();
        this.notify('Booking cancelled.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- examiner: slots ----------
 
    async createSlot() {
      try {
        await this.api('/api/examiner/slots', {
          method: 'POST',
          body: JSON.stringify({
            ...this.slot,
            examination_id: Number(this.slot.examination_id)
          })
        });
 
        this.slot = emptySlot();
 
        await this.load();
        this.notify('Slot created.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async editOwnSlot(s) {
      const date = prompt('Date (YYYY-MM-DD)', s.slot_date);
      if (date === null) return;
 
      const start = prompt('Start (HH:MM)', s.start_time);
      if (start === null) return;
 
      const end = prompt('End (HH:MM)', s.end_time);
      if (end === null) return;
 
      const capacity = prompt('Capacity', s.capacity);
      if (capacity === null) return;
 
      try {
        await this.api(`/api/examiner/slots/${s.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            slot_date: date,
            start_time: start,
            end_time: end,
            capacity: Number(capacity)
          })
        });
 
        await this.load();
        this.notify('Slot updated.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async deleteOwnSlot(s) {
      if (!confirm('Remove this slot?')) return;
 
      try {
        await this.api(`/api/examiner/slots/${s.id}`, { method: 'DELETE' });
 
        await this.load();
        this.notify('Slot removed.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    examinerComplete(e) {
      this.notify(
        'Only the Admin can change the examination status.',
        'alert-warning'
      );
    },
 
    // ---------- student: bookings ----------
 
    async book(id) {
      try {
        await this.api('/api/student/bookings', {
          method: 'POST',
          body: JSON.stringify({ slot_id: id })
        });
 
        await this.load();
        this.notify('Slot booked successfully.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async cancel(id) {
      if (!confirm('Cancel this booking?')) return;
 
      try {
        await this.api(`/api/student/bookings/${id}/cancel`, { method: 'POST' });
 
        await this.load();
        this.notify('Booking cancelled.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- examiner: evaluation ----------
 
    async openEvaluation(b) {
      this.selectedBooking = b;
 
      try {
        this.evalRubrics = (
          await this.api(`/api/examiner/bookings/${b.booking_id}/rubrics`)
        ).rubrics;
 
        // every criterion starts at 0
        this.evalScores = {};
        this.evalRubrics.forEach(r => {
          this.evalScores[r.id] = 0;
        });
 
        this.remarks = '';
        this.evaluationModal = true;
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async submitEvaluation() {
      try {
        const scores = this.evalRubrics.map(r => ({
          rubric_id: r.id,
          marks_obtained: Number(this.evalScores[r.id] || 0)
        }));
 
        await this.api('/api/examiner/evaluations', {
          method: 'POST',
          body: JSON.stringify({
            booking_id: this.selectedBooking.booking_id,
            scores,
            remarks: this.remarks
          })
        });
 
        this.evaluationModal = false;
 
        await this.load();
        this.notify('Evaluation submitted.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- student: profile ----------
 
    async saveProfile() {
      try {
        await this.api('/api/student/profile', {
          method: 'PUT',
          body: JSON.stringify(this.profile)
        });
 
        this.notify('Profile updated.', 'alert-success');
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    // ---------- student: CSV export ----------
 
    async requestExport() {
      try {
        const d = await this.api('/api/student/exports', { method: 'POST' });
 
        this.exportTask = d.task_id;
 
        this.notify(
          'CSV export queued. You will be alerted when it is ready.',
          'alert-success'
        );
 
        // poll every 2.5 s until the job finishes or fails
        this.stopExportTimer();
        this.exportTimer = setInterval(() => this.pollExport(), 2500);
      } catch (e) {
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async pollExport() {
      if (!this.exportTask) return;
 
      try {
        const d = await this.api(`/api/student/exports/${this.exportTask}`);
 
        if (d.job.status === 'COMPLETED') {
          this.stopExportTimer();
 
          this.notify(d.job.alert || 'Your CSV export is ready.', 'alert-success');
 
          // starts the file download
          window.location.href = d.job.download_url;
 
        } else if (d.job.status === 'FAILED') {
          this.stopExportTimer();
 
          this.notify(d.job.error || 'Export failed.', 'alert-danger');
        }
      } catch (e) {
        this.stopExportTimer();
        this.notify(e.message, 'alert-danger');
      }
    },
 
    async checkExport() {
      await this.pollExport();
 
      // timer still running means the job isn't finished yet
      if (this.exportTimer) {
        this.notify('Export is still processing.', 'alert-info');
      }
    }
 
  }
 
}).mount('#app');
 