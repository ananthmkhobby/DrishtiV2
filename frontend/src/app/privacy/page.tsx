import { Legal } from "@/components/Legal";

export default function Privacy() {
  return (
    <Legal title="Privacy Policy" updated="[date]">
      <p>Drishti is used by children, so we collect only what we need and we ask you, as parent or guardian, to agree first. [Company legal name] is responsible for your data (the &quot;data fiduciary&quot; under India&apos;s Digital Personal Data Protection Act, 2023).</p>

      <h2>What we collect</h2>
      <ul>
        <li><b>About you:</b> your name, place, and WhatsApp phone number, and when you accepted these policies.</li>
        <li><b>About each child:</b> first name, age, grade, school, a chosen picture, and a secret code (stored scrambled, not readable by us).</li>
        <li><b>Learning activity:</b> homework you add, your child&apos;s answers and progress, and the photos of their work that they show the device so it can check them.</li>
        <li><b>Work history:</b> so your child can revise later, we keep a record of each homework or lesson: the questions, what your child wrote (as text read from their page), the correct answers, how they got there, and tips on mistakes. Your child sees this under &quot;My work&quot;, and answers are shown only once a question is finished. [Confirm retention period for work photos; the history screen shows text only.]</li>
        <li><b>Voice:</b> if your child talks to the buddy, the device records their voice only while the microphone is on, and sends the clip to a speech-to-text service to turn it into words. We do not keep the recording after it has been turned into text. [Confirm: not stored.]</li>
        <li><b>Chats:</b> what your child types or says to the buddy, and pages or PDFs they show it, are sent to our AI provider to produce a reply. When your child taps &quot;Ask buddy to explain&quot; on a finished question, that question, their written work and the answer are sent too. We do not keep a copy of the chat after the reply is shown. [Confirm: not stored.]</li>
        <li><b>Spoken replies:</b> the buddy&apos;s written reply is sent to a text-to-speech service to make a natural voice. To save time and cost, we keep the generated audio on our server, labelled only by a code (not by child or family), and reuse it. [Confirm retention and clean-up period.]</li>
        <li><b>WhatsApp:</b> the phone number and the text of the message you send us to confirm your number.</li>
      </ul>

      <h2>What we do not do</h2>
      <ul>
        <li>We do not show advertising to children or track them to target adverts.</li>
        <li>We do not sell personal data.</li>
        <li>We do not use your child&apos;s data to build behavioural profiles for anyone else.</li>
      </ul>

      <h2>Why we use it</h2>
      <p>To set up your family, link your device, check your child&apos;s work, show you their progress, keep chats safe and suitable, and support you if something goes wrong.</p>

      <h2>Who else handles it</h2>
      <ul>
        <li><b>AI provider ([OpenAI]):</b> receives chat text, voice clips (for speech-to-text), the text of replies (for spoken voice), and page images, PDF text and work photos to generate replies. Pages are first read on the device or our server; an image is sent to the AI provider only for the parts that are unclear, such as handwriting or maths. This may happen outside India. [Confirm provider terms and data-retention settings, including opting out of training.]</li>
        <li><b>WhatsApp / Meta:</b> carries the confirmation message.</li>
        <li><b>Hosting and storage providers:</b> [names and locations].</li>
      </ul>
      <p>We share data with no one else unless the law requires it.</p>

      <h2>How long we keep it</h2>
      <p>Work history is kept so your child can revise, for as long as your account is active, unless you delete it. Otherwise, for as long as your account is active. When you ask us to delete it, or after [period] of inactivity, we delete your family&apos;s data within [period], except what the law makes us keep.</p>

      <h2>Your choices and rights</h2>
      <ul>
        <li>See, correct or delete your or your child&apos;s data.</li>
        <li>Withdraw your consent at any time. Drishti will then stop working for your family.</li>
        <li>Name someone to act for you, and make a complaint.</li>
      </ul>
      <p>Write to [privacy email]. If we do not resolve a complaint, you can approach the Data Protection Board of India.</p>

      <h2>Security</h2>
      <p>Data is sent over encrypted connections, access is limited to your family&apos;s account, and each child&apos;s secret code is stored scrambled. No system is perfectly secure; we will tell you and the authorities if a breach affects you, as the law requires.</p>

      <h2>Grievance officer</h2>
      <p>[Name], [email], [phone], [address].</p>

      <h2>Changes</h2>
      <p>If we change this policy in a way that matters, we will tell you and ask again where the law requires.</p>
    </Legal>
  );
}
