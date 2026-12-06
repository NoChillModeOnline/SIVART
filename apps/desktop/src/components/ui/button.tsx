import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "../../lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-lg text-xs font-semibold transition-[filter,background-color,color,border-color] duration-150 active:scale-[0.97] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:pointer-events-none disabled:opacity-40",
  {
    variants: {
      variant: {
        default: "border border-border bg-panel-2/70 text-text hover:border-accent/60 hover:bg-panel-2",
        /** The signal gradient: the action you can take. */
        primary: "btn-signal",
        danger: "border border-bad/70 bg-bad/15 text-bad hover:bg-bad/25",
        ghost: "text-muted hover:bg-panel-2 hover:text-text",
        /** Amber: the action that hands the assistant your authority. Only on an approval. */
        approve: "btn-approve",
      },
      size: { sm: "h-7 px-2.5", md: "h-8 px-3.5" },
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
