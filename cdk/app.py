#!/usr/bin/env python3
"""CDK application entry point for HackOps AI platform."""

import aws_cdk as cdk

from stacks.core_stack import CoreStack
from stacks.scraper_stack import ScraperStack
from stacks.pipeline_stack import PipelineStack
from stacks.api_stack import ApiStack
from stacks.frontend_stack import FrontendStack
from stacks.telegram_stack import TelegramStack

app = cdk.App()

core = CoreStack(app, "HackOpsCore")

scraper = ScraperStack(
    app,
    "HackOpsScraper",
    table=core.table,
    dlq=core.dlq,
)

pipeline = PipelineStack(
    app,
    "HackOpsPipeline",
    scraper_lambdas=scraper.scraper_lambdas,
    table=core.table,
    dlq=core.dlq,
    scheduler_rule=core.scheduler_rule,
)

ApiStack(
    app,
    "HackOpsApi",
    table=core.table,
    state_machine_arn=pipeline.state_machine.state_machine_arn,
)

FrontendStack(app, "HackOpsFrontend")

TelegramStack(
    app,
    "HackOpsTelegram",
    table=core.table,
)

app.synth()
