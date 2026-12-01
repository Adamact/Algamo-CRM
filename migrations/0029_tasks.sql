-- Tasks (Uppgifter, #41) on companies, contacts and deals. Runs as crm_owner.
-- Manual to-dos only; the automatic follow-up queue (FUP) reads them through
-- crm.kunder.tasks.list_open_tasks.

create table tasks (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    title text not null constraint tasks_title_length check (length(btrim(title)) between 1 and 200),
    description text constraint tasks_description_length check (length(description) <= 10000),
    due_date date,
    status text not null default 'todo'
        constraint tasks_status_check check (status in ('todo', 'in_progress', 'done')),
    completed_at timestamptz,
    completed_by_user_id uuid,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint tasks_organization_id_id_key unique (organization_id, id),
    constraint tasks_completed_by_fkey foreign key (organization_id, completed_by_user_id)
        references memberships (organization_id, user_id),
    constraint tasks_completed_check check ((status = 'done') = (completed_at is not null))
);

select crm_add_owner_column('tasks', 'assignee_user_id');

create index tasks_open_idx on tasks (organization_id, assignee_user_id, status, due_date)
    where deleted_at is null;
create index tasks_organization_id_deleted_at_idx on tasks (organization_id, deleted_at);

create trigger tasks_set_updated_at before update on tasks
    for each row execute function set_updated_at();
select crm_enable_org_rls('tasks');
select crm_track_history('tasks', 'task');

create table task_links (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    task_id uuid not null,
    company_id uuid,
    person_id uuid,
    deal_id uuid,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint task_links_organization_id_id_key unique (organization_id, id),
    constraint task_links_one_target check (num_nonnulls(company_id, person_id, deal_id) = 1),
    constraint task_links_task_fkey foreign key (organization_id, task_id)
        references tasks (organization_id, id),
    constraint task_links_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint task_links_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id),
    constraint task_links_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id)
);

create unique index task_links_company_key on task_links (organization_id, task_id, company_id)
    where company_id is not null and deleted_at is null;
create unique index task_links_person_key on task_links (organization_id, task_id, person_id)
    where person_id is not null and deleted_at is null;
create unique index task_links_deal_key on task_links (organization_id, task_id, deal_id)
    where deal_id is not null and deleted_at is null;
create index task_links_organization_company_idx on task_links (organization_id, company_id);
create index task_links_organization_person_idx on task_links (organization_id, person_id);
create index task_links_organization_deal_idx on task_links (organization_id, deal_id);
create index task_links_organization_task_idx on task_links (organization_id, task_id);

create trigger task_links_set_updated_at before update on task_links
    for each row execute function set_updated_at();
select crm_enable_org_rls('task_links');
select crm_track_history('task_links', 'task_link');
