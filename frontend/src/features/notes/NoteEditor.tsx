import { EditorContent, type JSONContent, useEditor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';

import type { NoteBody } from '@/api/notes';

import './notes.css';

/**
 * The note schema (#40): paragraphs, headings 1-3, bulleted and numbered lists, hard
 * breaks; bold, italic and links (http, https, mailto). Pasted Word or Outlook text is
 * reduced to these, because nothing else exists in the schema. The server sanitizes too.
 */
export const noteExtensions = [
  StarterKit.configure({
    heading: { levels: [1, 2, 3] },
    blockquote: false,
    code: false,
    codeBlock: false,
    horizontalRule: false,
    strike: false,
    underline: false,
    link: {
      openOnClick: false,
      protocols: ['http', 'https', 'mailto'],
      isAllowedUri: (url, ctx) => /^(https?:|mailto:)/i.test(url) && ctx.defaultValidate(url),
      HTMLAttributes: { rel: 'noopener noreferrer', target: '_blank' },
    },
  }),
];

export const EMPTY_BODY: NoteBody = { type: 'doc', content: [{ type: 'paragraph' }] };

interface NoteEditorProps {
  value: NoteBody;
  onChange?: (body: NoteBody) => void;
  onBlur?: () => void;
  editable?: boolean;
  label: string;
}

/** Tiptap with a small toolbar; read-only it renders a stored note safely (no HTML). */
export function NoteEditor({ value, onChange, onBlur, editable = true, label }: NoteEditorProps) {
  const { t } = useTranslation();
  const editor = useEditor({
    extensions: noteExtensions,
    // Tiptap would add its base styles in a runtime <style> element, which the CSP
    // (style-src without 'unsafe-inline') blocks. They are in notes.css instead.
    injectCSS: false,
    content: value as JSONContent,
    editable,
    editorProps: {
      attributes: {
        'aria-label': label,
        class: editable
          ? 'note-editor__content'
          : 'note-editor__content note-editor__content--view',
        ...(editable ? { role: 'textbox', 'aria-multiline': 'true' } : {}),
      },
    },
    onUpdate: ({ editor: current }) => onChange?.(current.getJSON() as NoteBody),
    onBlur: () => onBlur?.(),
  });

  useEffect(() => {
    editor?.setEditable(editable);
  }, [editor, editable]);

  if (!editor) return null;

  function setLink() {
    if (!editor) return;
    const previous = editor.getAttributes('link').href as string | undefined;
    const url = window.prompt(t('notes.linkPrompt'), previous ?? 'https://');
    if (url === null) return;
    if (url === '') editor.chain().focus().unsetLink().run();
    else editor.chain().focus().setLink({ href: url }).run();
  }

  const tools = [
    {
      key: 'bold',
      label: t('notes.bold'),
      run: () => editor.chain().focus().toggleBold().run(),
      active: editor.isActive('bold'),
    },
    {
      key: 'italic',
      label: t('notes.italic'),
      run: () => editor.chain().focus().toggleItalic().run(),
      active: editor.isActive('italic'),
    },
    {
      key: 'heading',
      label: t('notes.heading'),
      run: () => editor.chain().focus().toggleHeading({ level: 2 }).run(),
      active: editor.isActive('heading'),
    },
    {
      key: 'bullets',
      label: t('notes.bullets'),
      run: () => editor.chain().focus().toggleBulletList().run(),
      active: editor.isActive('bulletList'),
    },
    {
      key: 'numbers',
      label: t('notes.numbers'),
      run: () => editor.chain().focus().toggleOrderedList().run(),
      active: editor.isActive('orderedList'),
    },
    { key: 'link', label: t('notes.link'), run: setLink, active: editor.isActive('link') },
  ];

  return (
    <div className="note-editor">
      {editable && (
        <div className="note-editor__toolbar" role="toolbar" aria-label={t('notes.formatting')}>
          {tools.map((tool) => (
            <button
              key={tool.key}
              type="button"
              className="button"
              aria-pressed={tool.active}
              onMouseDown={(event) => event.preventDefault()}
              onClick={tool.run}
            >
              {tool.label}
            </button>
          ))}
        </div>
      )}
      <EditorContent editor={editor} />
    </div>
  );
}
