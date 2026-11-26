-- Fix: interviews.transcript must stay a JSON array.
-- The deployed append_transcript() was overwriting the column with a single
-- object. The app now does a read-modify-write instead of calling the RPC,
-- but this restores a correct function and repairs existing rows.

create or replace function public.append_transcript(
    p_interview_id text,
    p_chunk jsonb
)
returns void
language sql
as $$
  insert into public.interviews (id, transcript)
  values (p_interview_id, jsonb_build_array(p_chunk))
  on conflict (id)
  do update set transcript =
    (case jsonb_typeof(public.interviews.transcript)
       when 'array'  then public.interviews.transcript
       when 'object' then jsonb_build_array(public.interviews.transcript)
       else '[]'::jsonb
     end) || jsonb_build_array(p_chunk);
$$;

-- Repair rows that were stored as a single object
update public.interviews
   set transcript = jsonb_build_array(transcript)
 where jsonb_typeof(transcript) = 'object';
