/**
 * Drishti parent survey: builds the Google Form and adds 5 sample responses.
 *
 * HOW TO RUN
 *  1. Go to script.google.com, click New project, delete the default code, paste this file.
 *  2. Pick the function  createDrishtiSurvey  at the top and click Run.
 *  3. Allow the permissions when asked (it needs to create a Form).
 *  4. Open View > Logs (or Execution log) for the edit link, the share link and the response sheet link.
 *
 * To add only the sample records to a form you already made, run  addSamples()  after setting FORM_ID below.
 * To delete the sample records before real use, open the form's Responses tab and choose Delete all responses.
 */

var FORM_ID = ''; // optional: paste a form id here if you only want to run addSamples()

var TITLE = 'Drishti parent survey';
var INTRO =
  'We are building Drishti, a small study device for kids. A child places a notebook in front of it. Drishti reads the page, listens, ' +
  'and gives hints in a friendly voice without giving the answer. It sends the parent a progress summary and can show hints on the TV. ' +
  'It also has a safe "neighbourhood" where kids earn play time after finishing homework.\n\n' +
  'It takes about 5 minutes. Your answers are anonymous unless you choose to share contact details. Thank you for your honest feedback.';

// type: choice (one answer), multi (many answers), scale (1 to 5), text, para
var QUESTIONS = [
  { section: 'About your child' },
  { id: 'cls', t: "Child's class", type: 'choice', req: true, opts: ['Nursery to 2', '3 to 5', '6 to 8', '9 to 10', '11 to 12'] },
  { id: 'board', t: 'Board', type: 'choice', req: true, opts: ['CBSE', 'ICSE', 'State board', 'IB or Cambridge', 'Other'] },
  { id: 'hours', t: 'How many hours a day does your child study at home?', type: 'choice', opts: ['Under 1', '1 to 2', '2 to 3', 'More than 3'] },
  { id: 'help', t: 'What help does your child use now?', type: 'multi', opts: ['Tuition or coaching', 'Learning app', 'YouTube', 'Parent helps', 'School only', 'Nothing'] },
  { id: 'hard', t: 'What is the hardest part of home study for you?', type: 'multi',
    opts: ['Getting the child to start', 'Staying focused', 'Checking the work', 'Explaining concepts', 'Time to sit with them', 'Screen distraction'] },

  { section: 'The idea' },
  { id: 'useful', t: 'How useful would a device like this be for your child?', type: 'scale', req: true, lo: 'Not useful', hi: 'Very useful' },
  { id: 'feat', t: 'Which features matter most? Pick up to 3.', type: 'multi', max: 3,
    opts: ['Reads the notebook and checks the work', 'Hints that lead the child to the answer, no copying', 'Voice conversation (ask doubts out loud)',
           'Daily progress summary on WhatsApp', 'Homework from the school note or textbook chapter', 'Revision reminders for weak topics',
           'Hints on the TV while the child writes', 'Safe neighbourhood and games as a reward', 'Exam practice (JEE, NEET, Olympiads)'] },
  { id: 'cam', t: 'How comfortable are you with a camera looking at your child\'s notebook?', type: 'scale', lo: 'Not comfortable', hi: 'Very comfortable' },
  { id: 'camwhy', t: 'Anything about the camera that worries you or that would help you trust it? (optional)', type: 'para' },
  { id: 'screen', t: 'Is your child happy to use a screen for study?', type: 'choice', opts: ['Yes', 'Sometimes', 'No'] },

  { section: 'Price' },
  { id: 'buy', t: 'Would you consider buying a device like this for your child?', type: 'choice', req: true,
    opts: ['Yes, definitely', 'Probably', 'Not sure', 'Probably not', 'No'] },
  { id: 'price', t: 'What price feels right for the device alone, paid one time? (in rupees)', type: 'choice', req: true,
    opts: ['Under 3,000', '3,000 to 6,000', '6,000 to 10,000', '10,000 to 15,000', '15,000 to 20,000', 'Over 20,000'] },
  { id: 'expect', t: 'If it costs 10,000 to 15,000, what would you expect for that price?', type: 'multi',
    opts: ['Replaces some tuition', 'Works for all my children', 'Free software updates', 'Warranty of 2 years or more',
           'Works without an expensive subscription', 'A syllabus match for my board', 'Other'] },
  { id: 'pay', t: 'Which payment option would you prefer?', type: 'choice',
    opts: ['One-time payment', 'Easy monthly instalments (EMI)', 'Low device cost plus a monthly plan', 'Free device with a yearly plan'] },
  { id: 'why', t: 'If you would not spend 10,000 to 15,000, what is the main reason? (skip if you would)', type: 'multi',
    opts: ['Too expensive for what it does', 'My phone or tablet can already do this', 'Not sure it helps with marks', 'Worried about screen time',
           'Worried about the camera and privacy', 'My child would not use it', 'I prefer a human tutor', 'Other'] },

  { section: 'Concerns and gaps' },
  { id: 'worry', t: 'What worries you most?', type: 'multi',
    opts: ['Camera and data privacy', 'Too much screen time', 'Wrong answers from AI', 'Child depending on it', 'Safety of online contact',
           'Poor Hindi or local-language support', 'Reliability and repair'] },
  { id: 'lang', t: 'Which languages should it support?', type: 'multi', req: true,
    opts: ['English', 'Hindi', 'Kannada', 'Tamil', 'Telugu', 'Marathi', 'Bengali', 'Malayalam', 'Other'] },
  { id: 'yes', t: 'What would make you say yes? (optional)', type: 'para' },
  { id: 'missing', t: 'What is missing, or what should we change? (optional)', type: 'para' },

  { section: 'Optional' },
  { id: 'trial', t: 'Would you like to try it for free and give feedback?', type: 'choice', opts: ['Yes', 'No'] },
  { id: 'contact', t: 'If yes, your WhatsApp number or email (optional)', type: 'text' },
  { id: 'city', t: 'Your city (optional)', type: 'text' }
];

// Five invented parents. Keys are the question ids above; values must match the options exactly.
var SAMPLES = [
  { cls: '6 to 8', board: 'CBSE', hours: '1 to 2', help: ['Parent helps', 'YouTube'], hard: ['Staying focused', 'Checking the work'],
    useful: 5, feat: ['Reads the notebook and checks the work', 'Hints that lead the child to the answer, no copying', 'Daily progress summary on WhatsApp'],
    cam: 4, camwhy: 'Fine if photos are deleted after a few weeks.', screen: 'Sometimes',
    buy: 'Probably', price: '10,000 to 15,000', expect: ['Replaces some tuition', 'Free software updates'], pay: 'Easy monthly instalments (EMI)',
    worry: ['Camera and data privacy', 'Wrong answers from AI'], lang: ['English', 'Kannada'], yes: 'A free trial week and proof that marks improve.',
    missing: 'Kannada voice for my mother, who sits with him.', trial: 'Yes', contact: '98xxxxxx01', city: 'Bengaluru' },

  { cls: '9 to 10', board: 'ICSE', hours: '2 to 3', help: ['Tuition or coaching', 'Learning app'], hard: ['Explaining concepts', 'Time to sit with them'],
    useful: 4, feat: ['Voice conversation (ask doubts out loud)', 'Revision reminders for weak topics', 'Exam practice (JEE, NEET, Olympiads)'],
    cam: 3, camwhy: '', screen: 'Yes',
    buy: 'Yes, definitely', price: '15,000 to 20,000', expect: ['Replaces some tuition', 'Warranty of 2 years or more', 'A syllabus match for my board'], pay: 'One-time payment',
    worry: ['Wrong answers from AI', 'Reliability and repair'], lang: ['English', 'Hindi'], yes: 'Accurate Maths and Science doubts, in ICSE style.',
    missing: 'Past papers and timed tests.', trial: 'Yes', contact: 'parent02@example.com', city: 'Pune' },

  { cls: '3 to 5', board: 'State board', hours: 'Under 1', help: ['School only'], hard: ['Getting the child to start', 'Screen distraction'],
    useful: 3, feat: ['Safe neighbourhood and games as a reward', 'Hints on the TV while the child writes', 'Homework from the school note or textbook chapter'],
    cam: 2, camwhy: 'I do not want a camera in the house.', screen: 'No',
    buy: 'Probably not', price: '3,000 to 6,000', expect: ['Works without an expensive subscription'], pay: 'Low device cost plus a monthly plan',
    worry: ['Camera and data privacy', 'Too much screen time', 'Safety of online contact'], lang: ['Kannada', 'English'], yes: '',
    why: ['Too expensive for what it does', 'Worried about the camera and privacy', 'Worried about screen time'],
    missing: 'A cheaper version without the camera.', trial: 'No', contact: '', city: 'Mysuru' },

  { cls: '11 to 12', board: 'CBSE', hours: 'More than 3', help: ['Tuition or coaching', 'YouTube'], hard: ['Explaining concepts', 'Checking the work'],
    useful: 4, feat: ['Exam practice (JEE, NEET, Olympiads)', 'Reads the notebook and checks the work', 'Revision reminders for weak topics'],
    cam: 4, camwhy: '', screen: 'Yes',
    buy: 'Not sure', price: '6,000 to 10,000', expect: ['Replaces some tuition', 'Works without an expensive subscription'], pay: 'Free device with a yearly plan',
    worry: ['Wrong answers from AI'], lang: ['English'], yes: 'If it solves JEE-level problems correctly and shows where my son went wrong.',
    why: ['Not sure it helps with marks', 'My phone or tablet can already do this'],
    missing: 'Hard problem sets and a fast way to log mistakes.', trial: 'Yes', contact: '99xxxxxx04', city: 'Hyderabad' },

  { cls: '6 to 8', board: 'CBSE', hours: '1 to 2', help: ['Learning app', 'Parent helps'], hard: ['Staying focused', 'Time to sit with them'],
    useful: 5, feat: ['Hints that lead the child to the answer, no copying', 'Voice conversation (ask doubts out loud)', 'Daily progress summary on WhatsApp'],
    cam: 5, camwhy: '', screen: 'Yes',
    buy: 'Yes, definitely', price: '10,000 to 15,000', expect: ['Works for all my children', 'Free software updates', 'Warranty of 2 years or more'], pay: 'Easy monthly instalments (EMI)',
    worry: ['Child depending on it'], lang: ['English', 'Hindi', 'Tamil'], yes: 'Sitting with my daughter every evening is not possible; this would.',
    missing: 'A way for two children to share one device.', trial: 'Yes', contact: 'parent05@example.com', city: 'Chennai' }
];

function createDrishtiSurvey() {
  var form = FormApp.create(TITLE);
  form.setDescription(INTRO);
  form.setCollectEmail(false);
  form.setLimitOneResponsePerUser(false);
  form.setProgressBar(true);
  form.setConfirmationMessage('Thank you! Your feedback helps us build something genuinely useful for kids and parents.');

  var item, section = null;
  QUESTIONS.forEach(function (q) {
    if (q.section) { form.addSectionHeaderItem().setTitle(q.section); return; }
    switch (q.type) {
      case 'choice': item = form.addMultipleChoiceItem().setTitle(q.t).setChoiceValues(q.opts); break;
      case 'multi':
        item = form.addCheckboxItem().setTitle(q.t).setChoiceValues(q.opts);
        if (q.max) item.setValidation(FormApp.createCheckboxValidation().requireSelectAtMost(q.max).setHelpText('Please pick at most ' + q.max + '.').build());
        break;
      case 'scale': item = form.addScaleItem().setTitle(q.t).setBounds(1, 5).setLabels(q.lo, q.hi); break;
      case 'para': item = form.addParagraphTextItem().setTitle(q.t); break;
      default: item = form.addTextItem().setTitle(q.t);
    }
    item.setRequired(!!q.req);
  });

  var sheet = SpreadsheetApp.create(TITLE + ' (responses)');
  form.setDestination(FormApp.DestinationType.SPREADSHEET, sheet.getId());

  FORM_ID = form.getId();
  addSamples();

  Logger.log('Edit the form:   ' + form.getEditUrl());
  Logger.log('Share this link: ' + form.getPublishedUrl());
  Logger.log('Response sheet:  ' + sheet.getUrl());
}

/** Submits the five invented responses so the Responses tab and sheet have something to look at. */
function addSamples() {
  var form = FormApp.openById(FORM_ID);
  var itemsByTitle = {};
  form.getItems().forEach(function (it) { itemsByTitle[it.getTitle()] = it; });

  SAMPLES.forEach(function (s) {
    var resp = form.createResponse();
    QUESTIONS.forEach(function (q) {
      if (q.section) return;
      var v = s[q.id];
      if (v === undefined || v === '' || (Array.isArray(v) && !v.length)) return; // skipped question
      var item = itemsByTitle[q.t];
      var r;
      switch (q.type) {
        case 'choice': r = item.asMultipleChoiceItem().createResponse(v); break;
        case 'multi': r = item.asCheckboxItem().createResponse(v); break;
        case 'scale': r = item.asScaleItem().createResponse(v); break;
        case 'para': r = item.asParagraphTextItem().createResponse(v); break;
        default: r = item.asTextItem().createResponse(v);
      }
      resp.withItemResponse(r);
    });
    resp.submit();
  });
  Logger.log('Added ' + SAMPLES.length + ' sample responses.');
}
