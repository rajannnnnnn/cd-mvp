import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ImagePlus, Sparkles, Star, Trash2 } from 'lucide-react'
import { api, ok, type Schemas } from '@/api/client'
import { Spinner, Switch, useToast } from '@/ui'
import { tr } from '@/i18n/tr'
import { cx } from '@/lib/format'

type Picture = Schemas['PictureOut']
const MAX_MB = 5
const TYPES = ['image/jpeg', 'image/png']

/** Pictures (ADR 0064, 0065). `productId` set: a product's pictures (up to 2). Not set: the business's own pictures (up to 3), one of
 *  which may be the welcome picture. Every picture carries two texts the assistant reads: the business's own description (theirs to
 *  write and change) and, once picture reading is set up, what the AI saw in it. Checks happen here first (type, size, how many) for a
 *  quick answer; the server and the database check again. */
export function Pictures({ productId, canEdit = true }: { productId?: string; canEdit?: boolean }) {
  const toast = useToast(); const qc = useQueryClient()
  const business = !productId
  const max = business ? 3 : 2
  const key = business ? ['pictures', 'business'] : ['pictures', 'product', productId]
  const list = useQuery({
    queryKey: key,
    queryFn: () => (business ? ok(api.GET('/api/v1/business/pictures')) : ok(api.GET('/api/v1/products/{product_id}/pictures', { params: { path: { product_id: productId! } } }))),
    refetchInterval: (q) => ((q.state.data ?? []).some((p) => p.ai_status === 'pending') ? 4000 : false),   // the AI's reading arrives in a few seconds
  })
  const items = list.data ?? []
  const file = useRef<HTMLInputElement>(null)
  const [fresh, setFresh] = useState<string | null>(null)          // the picture just added: its description box gets the cursor
  const refresh = () => qc.invalidateQueries({ queryKey: key })

  const add = useMutation({
    mutationFn: async (f: File) => {
      const fd = new FormData(); fd.append('file', f)
      const opts = { body: fd as any, bodySerializer: (b: unknown) => b as FormData }
      return business ? ok(api.POST('/api/v1/business/pictures', opts as any)) : ok(api.POST('/api/v1/products/{product_id}/pictures', { params: { path: { product_id: productId! } }, ...opts } as any))
    },
    onSuccess: (p) => { setFresh((p as Picture)?.id ?? null); refresh() },
    onError: (e) => toast((e as Error).message, 'error'),
  })
  const pick = (f: File | undefined) => {
    if (!f) return
    if (!TYPES.includes(f.type)) { toast(tr('Please choose a JPEG or PNG photo. Those are what WhatsApp can send.'), 'error'); return }
    if (f.size > MAX_MB * 1024 * 1024) { toast(tr('That photo is larger than 5 MB. Please choose a smaller one.'), 'error'); return }
    add.mutate(f)
  }
  const edit = useMutation({
    mutationFn: ({ id, body }: { id: string; body: { description?: string | null; is_welcome?: boolean } }) =>
      business ? ok(api.PATCH('/api/v1/business/pictures/{picture_id}', { params: { path: { picture_id: id } }, body }))
        : ok(api.PATCH('/api/v1/products/{product_id}/pictures/{picture_id}', { params: { path: { product_id: productId!, picture_id: id } }, body: { description: body.description ?? null } })),
    onSuccess: refresh, onError: (e) => toast((e as Error).message, 'error'),
  })
  const remove = useMutation({
    mutationFn: (p: Picture) => (business ? ok(api.DELETE('/api/v1/business/pictures/{picture_id}', { params: { path: { picture_id: p.id } } }))
      : ok(api.DELETE('/api/v1/products/{product_id}/pictures/{picture_id}', { params: { path: { product_id: productId!, picture_id: p.id } } }))),
    onSuccess: () => { refresh(); toast(tr('Picture removed')) }, onError: (e) => toast((e as Error).message, 'error'),
  })

  // Pick a picture first; its description box appears next to it, with the cursor already there.
  return (
    <div className="space-y-3">
      {items.length > 0 && <ul className="space-y-3">
        {items.map((p) => (
          <li key={p.id} className={cx('grid grid-cols-[96px_minmax(0,1fr)] gap-3 rounded-xl border bg-surface p-2.5', p.is_welcome ? 'border-brand ring-2 ring-brand/20' : 'border-line', p.ai_unsuitable && 'opacity-70')}>
            <img src={p.url} alt={p.description ?? p.ai_description ?? tr('Picture')} className="h-24 w-24 rounded-lg object-cover" loading="lazy" />
            <div className="min-w-0 space-y-1.5">
              <textarea maxLength={300} rows={2} disabled={!canEdit} autoFocus={p.id === fresh} aria-label={tr('What does this picture show?')}
                className="textarea !min-h-0 text-sm" defaultValue={p.description ?? ''}
                placeholder={business ? tr('What does this picture show? e.g. Our place on MG Road') : tr('What does this picture show? e.g. Blue cotton kurta, front view')}
                onBlur={(e) => { const v = e.target.value.trim(); if (v !== (p.description ?? '')) edit.mutate({ id: p.id, body: { description: v || null } }) }} />
              <AiReading p={p} />
              <div className="flex flex-wrap items-center gap-3">
                {business && <label className="flex items-center gap-2 text-[12.5px] font-semibold"><Switch checked={p.is_welcome} disabled={!canEdit || !!p.ai_unsuitable} onChange={(v) => edit.mutate({ id: p.id, body: { is_welcome: v } })} label={tr('Send as a welcome to new customers')} /><Star className="h-3.5 w-3.5" />{tr('Send as a welcome to new customers')}</label>}
                <span className="flex-1" />
                {canEdit && <button type="button" className="btn btn-ghost btn-sm text-danger" disabled={remove.isPending} onClick={() => remove.mutate(p)}><Trash2 className="h-3.5 w-3.5" /> {tr('Remove')}</button>}
              </div>
            </div>
          </li>))}
      </ul>}
      {canEdit && items.length < max && (<>
        <button type="button" disabled={add.isPending} onClick={() => file.current?.click()} className="grid h-24 w-24 place-items-center rounded-xl border border-dashed border-line bg-surface2/50 text-muted transition hover:border-brand hover:text-brand-ink" aria-label={tr('Add a picture')} title={tr('Add a picture')}>
          {add.isPending ? <Spinner /> : <ImagePlus className="h-6 w-6" />}
        </button>
        <input ref={file} type="file" accept="image/jpeg,image/png" className="hidden" onChange={(e) => { pick(e.target.files?.[0]); e.target.value = '' }} />
      </>)}
      <p className="text-xs text-muted">{business
        ? tr('Up to 3 pictures, such as your entrance, your work or your team. One can be sent as a welcome to every new customer.')
        : tr('Up to 2 pictures. The assistant sends one when a customer wants to see this item.')} {tr('JPEG or PNG, up to 5 MB.')}</p>
    </div>
  )
}

/** What the AI saw in the picture, and any reason to look again. Nothing is shown while picture reading is not set up. */
function AiReading({ p }: { p: Picture }) {
  if (p.ai_status === 'pending') return <p className="flex items-center gap-1 text-[11px] text-muted"><Spinner />{tr('Looking at the picture…')}</p>
  return <>
    {p.ai_status === 'done' && p.ai_description && <p className="flex gap-1 text-[11px] leading-snug text-muted"><Sparkles className="mt-0.5 h-3 w-3 shrink-0" /><span><span className="font-semibold">{tr('The assistant sees:')}</span> {p.ai_description}</span></p>}
    {p.ai_unsuitable && <p className="flex gap-1 text-[11px] font-semibold leading-snug text-danger"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{tr('Not sent to customers: this picture looks unclear or private. Please use another one.')}</p>}
    {!p.ai_unsuitable && p.ai_fits_note === false && <p className="flex gap-1 text-[11px] font-semibold leading-snug text-warn"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{tr('Your description may not match this picture. Please check it.')}</p>}
  </>
}
