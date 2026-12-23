"""What a command would delete for good, read from its text before it runs.

2026-12-22: a cloud account's old servers, its database (its last snapshot skipped, its automatic
backups with it), seven snapshots and three buckets went in three commands, minutes after a promise
to show the list first. Two of the three were loops and the third was a heredoc, so nothing on
screen said what was about to go.

Both directions matter here. A list that leaves something out is a list somebody said yes to, and a
question about a build folder is one they learn to click through. The second table is longer than
the first on purpose. Nothing here runs a command: every test is about reading one.
"""

from __future__ import annotations

import random

import pytest

from kith.domain import wipes

HOME = "/Users/someone"
PROJECT = "/Users/someone/Kith/shop"


def ours(path: str) -> bool:
    """His workspace and the temp folders, the way `infra/permissions` answers it."""
    return path.startswith((f"{HOME}/Kith/", "/tmp/", "/private/tmp/", "/var/folders/"))


def read(command: str, files: dict[str, str] | None = None) -> wipes.Wipe | None:
    held = {(one if one.startswith("/") else f"{PROJECT}/{one}"): text for one, text in (files or {}).items()}
    return wipes.read(command, folder=PROJECT, home=HOME, files=held.get, ours=ours)


def items(command: str, files: dict[str, str] | None = None) -> list[str]:
    found = read(command, files)
    return list(found.items) if found else []


class TestTheListIsWhatWillGo:
    def test_the_servers_are_named_and_counted(self):
        assert items("aws ec2 terminate-instances --instance-ids i-0aaa i-0bbb --region eu-west-1") == [
            "Terminate 2 servers: i-0aaa, i-0bbb"
        ]

    def test_a_database_says_its_backups_go_with_it(self):
        """The part nobody reads in the flags: skipping the snapshot is what makes it final."""
        command = (
            "aws rds delete-db-instance --db-instance-identifier shop "
            "--skip-final-snapshot --delete-automated-backups"
        )
        assert items(command) == [
            "Delete database `shop`, without a last snapshot, and its automatic backups"
        ]

    def test_a_loop_over_names_is_one_line_with_all_of_them(self):
        command = """
        for s in shop-1 shop-2 shop-3 shop-4; do
          aws rds delete-db-snapshot --db-snapshot-identifier "$s" >/dev/null && echo "gone $s"
        done
        """
        assert items(command) == ["Delete 4 database snapshots: shop-1, shop-2, shop-3, shop-4"]
        found = read(command)
        assert found is not None and not found.unsure

    def test_a_list_kept_in_a_variable_or_an_array(self):
        assert items(
            'IDS="snap-1 snap-2"; for s in $IDS; do aws ec2 delete-snapshot --snapshot-id $s; done'
        ) == ["Delete 2 disk snapshots: snap-1, snap-2"]
        assert items('B=(logs media); for b in "${B[@]}"; do aws s3 rb "s3://shop-$b" --force; done') == [
            "Delete 2 buckets: shop-logs, shop-media, with everything in them"
        ]

    def test_a_heredoc_of_names_read_line_by_line(self):
        command = "while read -r b; do aws s3 rb s3://$b --force; done <<EOF\none\ntwo\nEOF"
        assert items(command) == ["Delete 2 buckets: one, two, with everything in them"]

    def test_a_shell_function_called_with_names(self):
        command = 'gone() { aws s3 rm "s3://$1" --recursive; }\ngone one\ngone two/old'
        assert items(command) == [
            "Empty bucket `one`",
            "Delete bucket folder `s3://two/old`, with everything in it",
        ]

    def test_several_things_in_one_command_are_several_lines(self):
        command = (
            "aws lightsail delete-instance --instance-name web-1 && "
            "aws lightsail delete-relational-database --relational-database-name shop --skip-final-snapshot; "
            "aws s3api delete-bucket --bucket shop-media"
        )
        assert items(command) == [
            "Delete server `web-1`",
            "Delete database `shop`, without a last snapshot, and its automatic backups",
            "Delete bucket `shop-media`",
        ]

    def test_inline_python_is_read(self):
        command = """python3 - <<'PY'
import boto3
rds = boto3.client("rds")
for name in ["shop-old", "shop-older"]:
    rds.delete_db_snapshot(DBSnapshotIdentifier=name)
boto3.client("ec2").terminate_instances(InstanceIds=["i-1", "i-2"])
PY"""
        assert items(command) == [
            "Delete 2 database snapshots: shop-old, shop-older",
            "Terminate 2 servers: i-1, i-2",
        ]

    def test_python_that_runs_a_command(self):
        command = """python3 -c "import subprocess
for v in ('vol-1','vol-2'):
    subprocess.run(['aws','ec2','delete-volume','--volume-id',v])" """
        assert items(command) == ["Delete 2 disks: vol-1, vol-2"]

    def test_a_script_file_is_read_and_named(self):
        files = {"tools/clean.sh": "#!/bin/bash\nset -e\naws s3 rb s3://$1 --force\n"}
        found = read("bash tools/clean.sh shop-media", files)
        assert found is not None
        assert found.items == ("Delete bucket `shop-media`, with everything in it",)
        assert found.scripts == ("tools/clean.sh",)

    def test_a_script_written_and_run_in_the_same_command(self):
        command = "cat > /tmp/x.sh <<'EOF'\naws s3 rb s3://one --force\nEOF\nbash /tmp/x.sh"
        assert items(command) == ["Delete bucket `one`, with everything in it"]

    def test_a_python_script_file(self):
        files = {
            "gone.py": "import boto3\ndef main():\n    boto3.client('s3').delete_bucket(Bucket='one')\n"
            "if __name__ == '__main__':\n    main()\n"
        }
        assert items("python3 gone.py", files) == ["Delete bucket `one`"]


class TestWhatCannotBeKnownIsSaid:
    def test_a_list_worked_out_as_it_runs_is_shown_as_the_command(self):
        """The claim that would hurt most: a short list that reads as the whole of it."""
        command = (
            "for s in $(aws rds describe-db-snapshots --query '[].Id' --output text); do "
            'aws rds delete-db-snapshot --db-snapshot-identifier "$s"; done'
        )
        found = read(command)
        assert found is not None and found.unsure
        assert len(found.items) == 1
        assert "database snapshots" in found.items[0]
        assert 'aws rds delete-db-snapshot --db-snapshot-identifier "$s"' in found.items[0]

    def test_a_list_that_is_partly_known(self):
        command = 'aws ec2 terminate-instances --instance-ids i-1 "$OTHER"'
        found = read(command)
        assert found is not None and found.unsure
        assert "i-1" in found.items[0]

    def test_piped_into_xargs(self):
        found = read("aws s3 ls | awk '{print $3}' | xargs -I{} aws s3 rb s3://{} --force")
        assert found is not None and found.unsure
        assert items("printf '%s\\n' one two | xargs -I{} aws s3 rb s3://{} --force") == [
            "Delete 2 buckets: one, two, with everything in them"
        ]


class TestEveryKindOfWipe:
    @pytest.mark.parametrize(
        ("command", "says"),
        [
            ("aws rds delete-db-cluster --db-cluster-identifier shop", "database cluster `shop`"),
            ("aws s3 rm s3://shop-media/ --recursive", "Empty bucket `shop-media`"),
            ("aws s3api delete-objects --bucket shop --delete file://all.json", "bucket `shop`"),
            ("aws cloudformation delete-stack --stack-name shop", "stack `shop`"),
            ("aws dynamodb delete-table --table-name carts", "table `carts`"),
            ("aws logs delete-log-group --log-group-name /shop/web", "log group `/shop/web`"),
            ("aws --profile old ec2 terminate-instances --instance-ids i-1", "server `i-1`"),
            ("gcloud compute instances delete web-1 web-2 --zone=a --quiet", "2 servers: web-1, web-2"),
            ("gcloud sql instances delete shop", "database `shop`"),
            ("gcloud projects delete shop-old", "project `shop-old`"),
            ("gsutil -m rm -r gs://shop-media", "Empty bucket `shop-media`"),
            ("az group delete --name shop --yes", "resource group `shop`"),
            ("az vm delete -g shop -n web-1 --yes", "server `web-1`"),
            ("doctl compute droplet delete 123 --force", "server `123`"),
            ("doctl databases delete abc", "database `abc`"),
            ("flyctl apps destroy shop --yes", "app `shop`"),
            ("fly volumes destroy vol_1", "disk `vol_1`"),
            ("heroku apps:destroy --app shop --confirm shop", "app `shop`"),
            ("heroku pg:reset DATABASE_URL -a shop", "`shop`"),
            ("vercel remove shop --yes", "`shop`"),
            ("npx vercel rm shop --yes", "`shop`"),
            ("supabase projects delete abcd", "project `abcd`"),
            ("supabase db reset --linked", "database"),
            ("terraform destroy -auto-approve", "Terraform"),
            ("terraform -chdir=infra destroy", "Terraform"),
            ("terraform apply -destroy -auto-approve", "Terraform"),
            ("pulumi destroy --yes", "Pulumi"),
            ("kubectl delete namespace shop", "namespace `shop`"),
            ("kubectl -n shop delete pvc data-0 data-1", "2 disks: data-0, data-1"),
            ("kubectl delete ns/shop", "namespace `shop`"),
            ("psql -h db.internal shop -c 'DROP TABLE carts, orders'", "2 tables: carts, orders"),
            ("psql \"$DATABASE_URL\" -c 'drop schema public cascade'", "schema `public`"),
            ("mysql -e 'DROP DATABASE shop'", "database `shop`"),
            ("psql shop <<EOF\nTRUNCATE TABLE carts;\nEOF", "table `carts`"),
            ("echo 'TRUNCATE carts;' | psql shop", "table `carts`"),
            ("docker exec -i pg psql -U shop -c 'DROP DATABASE shop'", "database `shop`"),
            ("dropdb --if-exists shop", "database `shop`"),
            ("docker volume rm shop_pgdata", "Docker volume `shop_pgdata`"),
            ("docker volume rm -f shop_pgdata", "Docker volume `shop_pgdata`"),
            ("docker compose -f prod.yml down --volumes", "Docker volumes"),
            ("docker volume prune -f", "Docker volume"),
            ("docker system prune -a --volumes -f", "Docker volume"),
            ("docker compose down -v", "Docker volumes"),
            ("gh repo delete someone/shop --yes", "repository `someone/shop`"),
            ("gh api -X DELETE repos/someone/shop", "repository `someone/shop`"),
            ("ssh web 'sudo rm -rf /srv/shop/releases'", "`/srv/shop/releases` on `web`"),
            ("ssh -i key.pem admin@web <<'EOF'\ncd /srv\nrm -rf shop\nEOF", "`/srv/shop` on `admin@web`"),
            ("bash -s -- shop <<'EOF'\naws s3 rb s3://$1 --force\nEOF", "bucket `shop`"),
            ("ssh web 'bash -s -- shop' <<'EOF'\nrm -rf /srv/$1\nEOF", "`/srv/shop` on `web`"),
            ("ssh web \"psql shop -c 'DROP TABLE carts'\"", "table `carts`"),
            (
                "aws ssm send-command --instance-ids i-1 --document-name AWS-RunShellScript "
                """--parameters 'commands=["rm -rf /srv/shop"]'""",
                "`/srv/shop`",
            ),
            ("rm -rf ~/Documents/old", "`~/Documents/old`"),
            ("cd ~/Documents && rm -r old", "`~/Documents/old`"),
            ("sudo rm -rf /", "`/`"),
            ('rm -rf "$HOME/Pictures"', "`~/Pictures`"),
            ("rm -rf ~/Kith", "`~/Kith`"),
            ("find ~/Documents -name '*.pdf' -delete", "~/Documents"),
            ("ls -d ~/Documents/old-* | xargs rm -rf", "~/Documents"),
            ("python3 -c \"import shutil; shutil.rmtree('/Users/someone/Documents/old')\"", "Documents/old"),
            ("node -e \"require('fs').rmSync('/Users/someone/Music', {recursive: true})\"", "~/Music"),
            ("mkfs.ext4 /dev/sdb1", "/dev/sdb1"),
            ("diskutil eraseDisk JHFS+ Untitled disk2", "disk"),
            ("sudo dd if=/dev/zero of=/dev/disk2 bs=1m", "/dev/disk2"),
            ("bash -c 'aws s3 rb s3://one --force'", "bucket `one`"),
            ("timeout 60 env AWS_PROFILE=old aws s3 rb s3://one", "bucket `one`"),
            ("true; (aws s3 rb s3://one)", "bucket `one`"),
            ("if true; then aws s3 rb s3://one; fi", "bucket `one`"),
            ("echo $(aws s3 rb s3://one)", "bucket `one`"),
            ("DROP TABLE carts;", "table `carts`"),
            ('psql shop --command="DROP TABLE carts"', "table `carts`"),
            ("mysql shop -e 'DELETE FROM carts'", "Empty table `carts`"),
            ("npx prisma migrate reset --force", "Prisma project"),
            ("bq rm -r -f -d shop:data", "dataset `shop:data`"),
            ("rm ~/Documents/*.pdf", "~/Documents/*.pdf"),
            ("ssh web \"find /srv/shop -name '*.log' -delete\"", "/srv/shop"),
            ("ls -d ~/Documents/old-* | xargs rm -rf", "with everything in them"),
        ],
    )
    def test_it_is_seen_and_named(self, command, says):
        found = items(command, {"all.json": "{}"})
        assert found, "nothing was read from it"
        assert says in " ".join(found)


class TestOrdinaryWorkIsSilent:
    """Every line here is a question somebody would learn to click through."""

    @pytest.mark.parametrize(
        "command",
        [
            # building, installing, cleaning up after a build
            "rm -rf dist build .next node_modules && npm ci && npm run build",
            "rm -rf ./coverage .pytest_cache **/__pycache__",
            f"rm -rf {PROJECT}/old",
            "rm -rf /tmp/shop-build /private/tmp/x",
            "rm -rf ~/Library/Caches/pip ~/.cache/uv",
            "rm -rf ~/Desktop/other/node_modules",
            "rm -rf ~/.npm/_npx ~/Library/Developer/Xcode/DerivedData/Shop-abc",
            "rm -rf ~/Desktop/other/node_modules/.bin /usr/local/lib/node_modules/pnpm",
            "python3 -c \"import shutil; out = HERE / 'Shop.iconset'; shutil.rmtree(out)\"",
            'T=$(mktemp -d); trap \'rm -rf "$T"\' EXIT; cp a "$T"',
            'rm -rf "$TMPDIR/shop"',
            'rm -rf "$BUILD_DIR"',
            "find . -name '*.pyc' -delete",
            "find . -name __pycache__ -type d -exec rm -rf {} +",
            "for d in $(find . -name node_modules -maxdepth 3); do rm -rf $d; done",
            "find . -name node_modules -prune | xargs rm -rf",
            "npm cache clean --force",
            "make clean",
            "cargo clean",
            "rm notes.md",
            "rm -f ~/Desktop/thing.zip",
            "rmdir empty",
            # git
            "git rm -r old",
            "git branch -D old && git push origin --delete old",
            "git worktree remove --force .worktrees/x",
            "git clean -fdx",
            "git commit -m 'drop table carts; terraform destroy; rm -rf /'",
            # talking about a wipe is not one
            "grep -rn 'aws rds delete-db-instance' scripts",
            "rg 'DROP TABLE' migrations",
            "echo 'run: aws s3 rb s3://one --force'",
            'echo "rm -rf /srv/shop" >> notes.md',
            "cat clean.sh",
            "sed -n 1,40p clean.sh",
            "bash -n clean.sh",
            "chmod +x clean.sh",
            "cat > clean.sh <<'EOF'\naws s3 rb s3://one --force\nEOF",
            "cat > migrations/002.sql <<'EOF'\nDROP TABLE carts;\nEOF",
            "man aws",
            "# aws s3 rb s3://one --force\nls",
            "python3 - <<'PY'\nprint('DROP TABLE carts')\nprint('aws s3 rb s3://one')\nPY",
            # looking
            "aws s3 ls s3://shop-media --recursive",
            "aws rds describe-db-snapshots --db-instance-identifier shop",
            "aws ec2 wait instance-terminated --instance-ids i-1",
            "aws s3 rm s3://shop-media --recursive --dryrun",
            "aws ec2 terminate-instances --instance-ids i-1 --dry-run",
            "aws rds delete-db-instance help",
            "aws s3 rm s3://shop-media/one.png",
            "terraform plan -destroy",
            "terraform destroy --help",
            "kubectl delete pod web-1",
            "kubectl delete ns shop --dry-run=client",
            "kubectl get ns",
            "gcloud compute instances list",
            "heroku logs --tail -a shop",
            "vercel env rm API_KEY production --yes",
            "bash clean.sh --dry-run",
            "bash clean.sh --help",
            # containers and databases that are nobody's data
            "docker rm -f web && docker rmi shop:old",
            "docker compose down",
            "docker compose -f docker-compose.test.yml down -v",
            "docker image prune -af",
            "docker volume rm shop_test_data",
            "dropdb --if-exists shop_test",
            "psql postgres -c 'DROP DATABASE IF EXISTS test_shop'",
            "psql shop_test -c 'DROP TABLE carts'",
            "psql postgresql://u:p@localhost:5432/shop_test -c 'TRUNCATE carts'",
            "sqlite3 dev.db 'DROP TABLE carts'",
            "sqlite3 :memory: 'DROP TABLE carts'",
            "psql shop -c 'select * from drops'",
            "psql shop -c \"SELECT * FROM log WHERE said = 'drop table carts'\"",
            "psql shop -c 'DELETE FROM carts WHERE id = 4'",
            "psql shop -c 'ALTER TABLE carts DROP COLUMN note'",
            "supabase db reset",
            "redis-cli flushall",
            # servers
            "ssh web 'rm -rf /tmp/shop-release'",
            "ssh web 'cd /srv/shop && rm -rf node_modules dist && npm ci'",
            "ssh web 'T=$(mktemp -d) && tar xf - -C $T && rm -rf \"$T\"'",
            "ssh web 'rm /srv/shop/web.pid'",
            "ssh web 'systemctl restart shop && df -h'",
            "rsync -az --delete dist/ web:/srv/shop/",
            "aws s3 sync dist s3://shop-site --delete",
            "aws sqs delete-message --queue-url q --receipt-handle r",
            "aws elbv2 deregister-targets --target-group-arn g --targets Id=i-1",
            "aws ecs deregister-task-definition --task-definition shop:4",
            "dropdb testdb",
            # odds and ends
            "python3 manage.py migrate",
            "npm run dev",
            "pytest -q tests/test_deleting_a_database.py",
            "curl -X DELETE http://localhost:8000/api/items/4",
            "truncate -s 0 server.log",
            "time make -j8",
            "case $1 in up) echo up;; esac",
            "",
        ],
    )
    def test_it_asks_nothing(self, command):
        assert read(command, {"clean.sh": "aws s3 rb s3://one --force\n"}) is None

    def test_a_script_with_a_subcommand_nobody_asked_for(self):
        """A project's one `./run` holds everything it can do. Starting the server is not the
        teardown three arms further down."""
        script = """#!/usr/bin/env bash
teardown() { terraform destroy -auto-approve; }
case "$1" in
  dev) npm run dev ;;
  down) teardown ;;
esac
"""
        assert read("./run dev", {"run": script}) is None
        assert items("./run down", {"run": script}) != []

    def test_an_app_that_can_delete_is_not_deleting(self):
        app = (
            "import boto3\ndef remove(name):\n    boto3.client('s3').delete_bucket(Bucket=name)\n\nserve()\n"
        )
        assert read("python3 app.py", {"app.py": app}) is None

    def test_a_script_that_only_lists_until_told_to_go_ahead(self):
        """Printing the list first is the behaviour being asked for. It is not the wipe."""
        script = (
            "import argparse, boto3\n"
            "parser = argparse.ArgumentParser()\n"
            "parser.add_argument('--apply', action='store_true')\n"
            "args = parser.parse_args()\n"
            "if args.apply:\n    boto3.client('s3').delete_bucket(Bucket='one')\n"
        )
        assert read("python3 gone.py", {"gone.py": script}) is None
        assert items("python3 gone.py --apply", {"gone.py": script}) == ["Delete bucket `one`"]


class TestItNeverBreaksTheShell:
    def test_no_text_makes_it_raise(self):
        """It runs in front of every command, so a shape it cannot read has to be survivable."""
        rng = random.Random(7)
        shapes = (
            "aws s3 rb s3://x | for do done if then fi case esac in $( ) ` ' \" \\ << <<- EOF \n ; && || & { } "
            "${a:-b} ${a[@]} $1 () (( )) [[ ]] <<< > >> 2>&1 rm -rf /srv ~ * {a,b} {1..3} xargs ssh web python3 -c "
            "while read x bash -c # = a=(b c) function f() psql DROP TABLE t; \t é"
        )
        pieces = shapes.split(" ")
        for _ in range(3000):
            read(" ".join(rng.choice(pieces) for _ in range(rng.randint(1, 14))))
            read("".join(rng.choice(pieces) for _ in range(rng.randint(1, 9))))

    def test_a_loop_inside_a_loop_does_not_run_away(self):
        inner = "aws s3 rb s3://$a$b$c"
        command = (
            "for a in {1..400}; do for b in {1..400}; do for c in {1..400}; do "
            + inner
            + "; done; done; done"
        )
        found = read(command)
        assert found is not None and found.unsure
