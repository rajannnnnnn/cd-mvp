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
  const [desc, setDesc] = useState('')
  const refresh = () => qc.invalidateQueries({ queryKey: key })

  const add = useMutation({
    mutationFn: async (f: File) => {
      const fd = new FormData(); fd.append('file', f); if (desc.trim()) fd.append('description', desc.trim())
      const opts = { body: fd as any, bodySerializer: (b: unknown) => b as FormData }
      return business ? ok(api.POST('/api/v1/business/pictures', opts as any)) : ok(api.POST('/api/v1/products/{product_id}/pictures', { params: { path: { product_id: productId! } }, ...opts } as any))
    },
    onSuccess: () => { setDesc(''); refresh(); toast(tr('Picture added')) },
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

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-3">
        {items.map((p) => (
          <figure key={p.id} className={cx('relative w-[180px] overflow-hidden rounded-xl border bg-surface', p.is_welcome ? 'border-brand ring-2 ring-brand/20' : 'border-line', p.ai_unsuitable && 'opacity-70')}>
            <img src={p.url} alt={p.description ?? p.ai_description ?? tr('Picture')} className="h-[120px] w-full object-cover" loading="lazy" />
            <figcaption className="space-y-1.5 p-2">
              <label className="block text-[11px] font-semibold text-muted">{tr('Your description')}
                <textarea maxLength={300} rows={2} disabled={!canEdit} className="mt-0.5 w-full resize-none rounded-md bg-surface2/50 px-1.5 py-1 text-xs font-normal text-ink outline-none placeholder:text-muted focus:ring-1 focus:ring-brand"
                  defaultValue={p.description ?? ''} placeholder={business ? tr('e.g. Our place on MG Road') : tr('e.g. Blue cotton kurta, front view')}
                  onBlur={(e) => { const v = e.target.value.trim(); if (v !== (p.description ?? '')) edit.mutate({ id: p.id, body: { description: v || null } }) }} />
              </label>
              <AiReading p={p} />
              {business && <label className="flex items-center gap-2 text-[11px] font-semibold"><Switch checked={p.is_welcome} disabled={!canEdit || !!p.ai_unsuitable} onChange={(v) => edit.mutate({ id: p.id, body: { is_welcome: v } })} label={tr('Welcome picture')} /><Star className="h-3 w-3" />{tr('Welcome picture')}</label>}
            </figcaption>
            {canEdit && <button type="button" aria-label={tr('Remove picture')} className="absolute right-1.5 top-1.5 grid h-7 w-7 place-items-center rounded-full bg-surface/90 text-danger shadow" disabled={remove.isPending} onClick={() => remove.mutate(p)}><Trash2 className="h-3.5 w-3.5" /></button>}
          </figure>))}
        {canEdit && items.length < max && (
          <div className="flex w-[180px] flex-col gap-2">
            <input maxLength={300} className="input !py-1.5 text-xs" value={desc} onChange={(e) => setDesc(e.target.value)}
              placeholder={business ? tr('Describe it (e.g. our front entrance)') : tr('Describe it (e.g. front view)')} aria-label={tr('Description of the picture')} />
            <button type="button" disabled={add.isPending} onClick={() => file.current?.click()} className="grid h-[120px] place-items-center rounded-xl border border-dashed border-line bg-surface2/50 text-sm font-semibold text-muted transition hover:border-brand hover:text-brand-ink">
              {add.isPending ? <Spinner /> : <span className="grid place-items-center gap-1"><ImagePlus className="h-6 w-6" />{tr('Add a picture')}</span>}
            </button>
            <input ref={file} type="file" accept="image/jpeg,image/png" className="hidden" onChange={(e) => { pick(e.target.files?.[0]); e.target.value = '' }} />
          </div>)}
      </div>
      <p className="text-xs text-muted">{business
        ? tr('Up to 3 pictures of your business, such as your entrance, your work or your team. Turn on “Welcome picture” on one, and the assistant sends it with its first reply to a new customer.')
        : tr('Up to 2 pictures. The assistant sends one when a customer wants to see this item.')} {tr('Describe each picture so the assistant knows what the customer is looking at. JPEG or PNG, up to 5 MB.')}</p>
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
