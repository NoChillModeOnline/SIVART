import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "../../lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-md border text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-scanner disabled:pointer-events-none disabled:opacity-40",
  {
    variants: {
      variant: {
        default: "border-line bg-pane text-zinc-100 hover:bg-zinc-800",
        primary: "border-auditor/60 bg-auditor/15 text-auditor hover:bg-auditor/25",
        danger: "border-fault/70 bg-fault/15 text-fault hover:bg-fault/30",
        ghost: "border-transparent text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100",
      },
      size: { sm: "h-7 px-2", md: "h-8 px-3" },
    },
    defaultVariants: { variant: "default", size: "md" },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export function Button({ className, variant, size, asChild = false, ...props }: ButtonProps) {
  const Comp = asChild ? Slot : "button";
  return <Comp className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}
